"""Stress test of the clustering engine on synthetic perturbations (see eval/synth.py).

  python eval/stress.py --features DIR --synth DIR [--rdap FILE] [--config FILE]
                        [--variants base,name,...] [--md OUT.md] [--json OUT.json] [--no-batch]

Single mode: every perturbed record is assigned, on its own, against a graph built from
the original items only (corpus = originals + that one record, as `ftf.run assign` does),
at the campaign and the tooling level. Outcomes per operator:
  ok_attach   attached to a group that contains the origin's truth group members
  wrong       attached to another group (for an expected-new record: any attach)
  ambiguous   engine said ambiguous
  false_new   expected attach, engine said new
  ok_new      expected new, engine said new

Batch mode: all perturbed records are added at once, groups rebuilt, and we report whether
two ORIGINAL truth groups ended up in one group (chaining / merging failure), per operator
and for everything together.

Variants (--variants) are named config or scoring changes applied in memory on top of
--config; the engine files are never modified. See VARIANTS below.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import copy
import dataclasses
import json
import os
import sys
import time

# FTF_ROOT: run against a frozen copy of the engine (ftf/ + config/) instead of the live project,
# useful while the engine is being edited.
ENGINE_ROOT = os.environ.get("FTF_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ENGINE_ROOT)

import ftf.graph as G  # noqa: E402
from ftf.graph import Config, Corpus, assign, build_graph, enrich_with_rdap, load_items, merge_visual_hashes  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEVELS = ("campaign", "tooling")
OUTCOMES = ("ok_attach", "wrong", "ambiguous", "false_new", "ok_new")


# ---------------------------------------------------------------- variants


def fam(cfg: Config, name: str, **kw) -> None:
    cfg.families[name] = dataclasses.replace(cfg.families[name], **kw)


def move_feature(cfg: Config, feature: str, src: str, dst: str) -> None:
    fam(cfg, src, features=tuple(f for f in cfg.families[src].features if f != feature))
    fam(cfg, dst, features=cfg.families[dst].features + (feature,))
    cfg.type_to_family[feature] = dst


def v_base(cfg):
    pass


def v_corr_cap(cfg):
    # corroboration may add at most 0.25x (was 0.5x) of the primary weight
    cfg.scoring["corroboration_cap"] = 0.25


def v_skeleton_corr(cfg):
    # an identical DOM tag sequence is what any page builder produces: corroboration only
    fam(cfg, "dom_skeleton", corroboration_only=True)


def v_favicon_corr(cfg):
    # favicons are reused by kits AND by unrelated sites (CMS defaults): own corroboration-only family
    fam(cfg, "kit_template", features=tuple(f for f in cfg.families["kit_template"].features if f != "favicon_sha256"))
    cfg.families["shared_favicon"] = G.Family(
        name="shared_favicon",
        tier="tooling",
        weight=0.3,
        kind="id",
        features=("favicon_sha256",),
        corroboration_only=True,
        describe="Same favicon file",
    )
    cfg.type_to_family["favicon_sha256"] = "shared_favicon"


def v_title_085(cfg):
    # an identical title alone may create a link (0.7 -> 0.85)
    fam(cfg, "same_copy", weight=0.85)


def v_text_floor(cfg):
    # near-identical text from cosine 0.75 (was 0.85); narrative below it
    fam(cfg, "near_identical_text", floor=0.75)
    fam(cfg, "narrative", ceiling=0.75)


def v_text_floor55(cfg):
    # measured: paraphrased copies keep cosine 0.58-0.73 to their origin; unrelated pairs <= 0.14
    fam(cfg, "near_identical_text", floor=0.55)
    fam(cfg, "narrative", ceiling=0.55)


def v_pixel_operator(cfg):
    # an ad pixel / ad account identifies the advertiser, not one campaign
    fam(cfg, "ad_account", tier="operator")


def v_visual_primary(cfg):
    fam(cfg, "shared_visuals", weight=1.0)


def _components_fraction(frac: float):
    def components(ids, edges):
        w = {}
        for e in edges:
            if e.linked:
                w[(e.a, e.b)] = w[(e.b, e.a)] = e.weight
        cl = {i: frozenset([i]) for i in ids}
        changed = True
        while changed:
            changed = False
            for e in sorted((e for e in edges if e.linked), key=lambda e: -e.weight):
                ca, cb = cl[e.a], cl[e.b]
                if ca is cb:
                    continue
                n = sum((x, y) in w for x in ca for y in cb)
                if n >= frac * len(ca) * len(cb):
                    m = ca | cb
                    for x in m:
                        cl[x] = m
                    changed = True
        groups = {id(c): sorted(c) for c in cl.values()}
        return sorted(groups.values(), key=lambda g: (-len(g), g))

    return components


def _df_distinct_init(orig_init):
    """Document frequency counts distinct value-sets: items whose values of a feature type are
    identical (duplicates, re-captures) count once for that type."""

    def init(self, items, cfg):
        orig_init(self, items, cfg)
        seen = collections.defaultdict(set)
        df = collections.defaultdict(collections.Counter)
        for it in items:
            for t, vals in it.features.items():
                key = frozenset(vals)
                if key in seen[t]:
                    continue
                seen[t].add(key)
                df[t].update(vals)
        self.df = df

    return init


def df_distinct():
    return patch_attr(G.Corpus, "__init__", _df_distinct_init(G.Corpus.__init__))


def linkage(frac):
    return lambda: patch_attr(G, "components", _components_fraction(frac))


VARIANTS = {
    "base": (v_base, None),
    "corr_cap": (v_corr_cap, None),
    "skeleton_corr": (v_skeleton_corr, None),
    "favicon_corr": (v_favicon_corr, None),
    "title_085": (v_title_085, None),
    "text_floor": (v_text_floor, None),
    "text_floor55": (v_text_floor55, None),
    "pixel_operator": (v_pixel_operator, None),
    "visual_primary": (v_visual_primary, None),
    "linkage50": (v_base, linkage(0.5)),
    "df_distinct": (v_base, df_distinct),
    "linkage34": (v_base, linkage(0.34)),
}


@contextlib.contextmanager
def no_patch():
    yield


# Engine-level (scoring) changes are simulated by wrapping functions of ftf.graph in this
# process only. They are proposals for the engine owner, not edits.


@contextlib.contextmanager
def patch_attr(obj, name, new):
    old = getattr(obj, name)
    setattr(obj, name, new)
    try:
        yield
    finally:
        setattr(obj, name, old)


def load_config(path: str, variant: str) -> tuple[Config, contextlib.AbstractContextManager]:
    cfg = Config.load(path)
    cfg = dataclasses.replace(
        cfg,
        families=dict(cfg.families),
        scoring=dict(cfg.scoring),
        thresholds=dict(cfg.thresholds),
        type_to_family=dict(cfg.type_to_family),
    )
    patch = no_patch()
    for part in variant.split("+"):
        fn, engine_patch = VARIANTS[part]
        fn(cfg)
        if engine_patch is not None:
            patch = engine_patch()  # only one engine patch per run
    return cfg, patch


# ---------------------------------------------------------------- helpers


def build_corpus(items, cfg, rdap):
    items = copy.deepcopy(items)
    enrich_with_rdap(items, rdap)
    if hasattr(G, "enrich_generic"):
        G.enrich_generic(items, None)  # as `ftf.run` without --data: shared hosts dropped, domain shape added
    merge_visual_hashes(items, cfg.scoring["phash_max_distance"])
    return Corpus(items, cfg)


def classify(a, expected: str, truth_members: set[str] | None) -> str:
    if a.decision == "ambiguous":
        return "ambiguous"
    if expected == "new":
        return "ok_new" if a.decision == "new" else "wrong"
    if a.decision == "new":
        return "false_new"
    return "ok_attach" if set(a.group) & truth_members else "wrong"


def merged_groups(groups, originals: set[str], label_of: dict[str, str]) -> list[list[str]]:
    """Groups that contain ORIGINAL items from two or more truth groups."""
    out = []
    for g in groups:
        labels = {label_of[m] for m in g if m in originals}
        if len(labels) >= 2:
            out.append(g)
    return out


# ---------------------------------------------------------------- runs


def run_single(originals, synth, manifest, cfg, rdap, truth):
    orig_ids = [it.id for it in originals]
    rows = []
    for m in manifest:
        item = synth[m["id"]]
        corpus = build_corpus(originals + [item], cfg, rdap)
        cache = {}
        row = dict(id=m["id"], op=m["op"], expected=m["expected"], origin=m["origin"])
        for level in LEVELS:
            t = truth[level]
            members = {i for i in orig_ids if m["origin"] and t.get(i) == t.get(m["origin"])}
            g = build_graph(corpus, level, orig_ids, hit_cache=cache)
            a = assign(item.id, g, hit_cache=cache)
            row[level] = classify(a, m["expected"], members)
            row[level + "_detail"] = dict(
                decision=a.decision,
                group=a.group,
                score=a.score,
                runner_up=a.runner_up,
                evidence=[
                    f"{h.family}+{h.contribution}" for h in (a.candidates[0]["evidence"] if a.candidates else [])
                ][:4],
            )
            if m.get("bridge_from"):
                src = m["bridge_from"]
                row[level + "_bridge_score"] = next((c["score"] for c in a.candidates if src in c["group"]), 0.0)
        rows.append(row)
    return rows


def run_batch(originals, synth, manifest, cfg, rdap, truth, subsets):
    orig = {it.id for it in originals}
    out = {}
    cache_all = {}
    corpus_all = None
    for name, ids in subsets.items():
        items = originals + [synth[i] for i in ids]
        corpus = build_corpus(items, cfg, rdap)
        res = {}
        for level in LEVELS:
            g = build_graph(corpus, level)
            merged = merged_groups(g.groups, orig, {i: truth[level][i] for i in orig})
            neg_attached = [
                i for i in ids if i.startswith("neg_") and any(not m.startswith("neg_") for m in g.group_of(i))
            ]
            man = truth.get("campaign_manual") if level == "campaign" else None
            merged_manual = merged_groups(g.groups, orig, {i: man[i] for i in orig}) if man else merged
            where = {m: n for n, gr in enumerate(g.groups) for m in gr}
            by_label = collections.defaultdict(set)
            for i in orig:
                by_label[truth[level][i]].add(where[i])
            splits = sorted(lb for lb, gs in by_label.items() if len(gs) > 1)
            res[level] = dict(
                splits=splits,
                merges=[sorted(x for x in gr if x in orig) for gr in merged],
                bridges=[sorted(x for x in gr if x not in orig)[:6] for gr in merged],
                negatives_grouped=len(neg_attached),
                merges_manual=[sorted(x for x in gr if x in orig) for gr in merged_manual],
                n_groups=sum(len(x) > 1 for x in g.groups),
            )
        out[name] = res
    return out


def summarize(rows):
    tab = collections.OrderedDict()
    for r in rows:
        op = r["op"] if not r["op"].startswith("decoy:") else "decoy (all types)"
        for level in LEVELS:
            tab.setdefault((op, level), collections.Counter())[r[level]] += 1
    return tab


def table_md(tab, level):
    ops = [op for op, lv in tab if lv == level]
    lines = [f"| operator ({level}) | n | " + " | ".join(OUTCOMES) + " |", "|---|---|" + "---|" * len(OUTCOMES)]
    tot = collections.Counter()
    for op in ops:
        c = tab[(op, level)]
        tot.update(c)
        lines.append(f"| {op} | {sum(c.values())} | " + " | ".join(str(c.get(o, 0) or "") for o in OUTCOMES) + " |")
    lines.append(f"| **total** | {sum(tot.values())} | " + " | ".join(str(tot.get(o, 0)) for o in OUTCOMES) + " |")
    return "\n".join(lines)


def score(rows):
    """Correct share overall, on expected-attach and on expected-new records, per level."""
    out = {}
    for level in LEVELS:
        att = [r for r in rows if r["expected"] == "attach"]
        neg = [r for r in rows if r["expected"] == "new"]
        out[level] = dict(
            attach_ok=sum(r[level] == "ok_attach" for r in att),
            attach_n=len(att),
            wrong=sum(r[level] == "wrong" for r in rows),
            new_ok=sum(r[level] == "ok_new" for r in neg),
            new_n=len(neg),
        )
    return out


def comparison_md(res):
    """One row per operator: correct counts (campaign / tooling) for every variant, plus batch merges."""
    names = list(res)
    ops = list(
        dict.fromkeys(r["op"] if not r["op"].startswith("decoy:") else "decoy (all)" for r in res[names[0]]["rows"])
    )
    good = ("ok_attach", "ok_new")
    lines = [
        "## Comparison of variants (correct campaign / correct tooling)",
        "",
        "| operator | n | " + " | ".join(names) + " |",
        "|---|---|" + "---|" * len(names),
    ]
    for op in ops:
        cells = []
        for v in names:
            rows = [r for r in res[v]["rows"] if (r["op"] if not r["op"].startswith("decoy:") else "decoy (all)") == op]
            cells.append(f"{sum(r['campaign'] in good for r in rows)} / {sum(r['tooling'] in good for r in rows)}")
        lines.append(f"| {op} | {len(rows)} | " + " | ".join(cells) + " |")

    def merges(v, subset, lv, key="merges"):
        b = res[v]["batch"].get(subset)
        return "-" if not b else str(len(b[lv][key]))

    for subset in ("ALL except decoys", "ALL"):
        lines.append(
            f"| batch merges, {subset} (campaign by-id / campaign manual / tooling) | | "
            + " | ".join(
                f"{merges(v, subset, 'campaign')} / {merges(v, subset, 'campaign', 'merges_manual')} / {merges(v, subset, 'tooling')}"
                for v in names
            )
            + " |"
        )
    lines.append(
        "| batch: decoy subsets causing a merge (campaign / tooling) | | "
        + " | ".join(
            f"{sum(bool(b['campaign']['merges']) for k, b in res[v]['batch'].items() if k.startswith('decoy:'))} / "
            f"{sum(bool(b['tooling']['merges']) for k, b in res[v]['batch'].items() if k.startswith('decoy:'))}"
            for v in names
        )
        + " |"
    )
    lines.append(
        "| batch ALL: truth groups split (campaign / tooling) | | "
        + " | ".join(
            f"{len(res[v]['batch']['ALL']['campaign']['splits'])} / {len(res[v]['batch']['ALL']['tooling']['splits'])}"
            if res[v]["batch"]
            else "-"
            for v in names
        )
        + " |"
    )
    lines.append(
        "| batch ALL: negatives grouped with known items (c / t) | | "
        + " | ".join(
            f"{res[v]['batch']['ALL']['campaign']['negatives_grouped']} / {res[v]['batch']['ALL']['tooling']['negatives_grouped']}"
            if res[v]["batch"]
            else "-"
            for v in names
        )
        + " |"
    )
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    ap.add_argument("--synth", required=True)
    ap.add_argument("--rdap")
    ap.add_argument("--config", default=os.path.join(ENGINE_ROOT, "config", "relations.toml"))
    ap.add_argument("--truth", default=os.path.join(HERE, "eval", "truth.json"))
    ap.add_argument("--variants", default="base")
    ap.add_argument("--md")
    ap.add_argument("--json")
    ap.add_argument("--no-batch", action="store_true")
    ap.add_argument("--ops", help="comma-separated operator filter (prefix match)")
    a = ap.parse_args(argv)

    with open(a.truth, encoding="utf-8") as fh:
        tr = json.load(fh)
    truth = {
        "campaign": tr["campaign"]["by_identifiers"],
        "tooling": tr["tooling"]["manual"],
        "campaign_manual": tr["campaign"]["manual"],
    }
    with open(os.path.join(a.synth, "manifest.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)["items"]
    if a.ops:
        pre = tuple(a.ops.split(","))
        manifest = [m for m in manifest if m["op"].startswith(pre)]
    originals = load_items(a.features)
    synth = {it.id: it for it in load_items(os.path.join(a.synth, "records"))}

    all_results, md = {}, []
    for variant in a.variants.split(","):
        t0 = time.time()
        cfg, patch = load_config(a.config, variant)
        with patch:
            rows = run_single(originals, synth, manifest, cfg, a.rdap, truth)
            batch = {}
            if not a.no_batch:
                subsets = collections.OrderedDict()
                for m in manifest:
                    key = m["op"] if not m["op"].startswith("decoy:") else m["op"]
                    subsets.setdefault(key, []).append(m["id"])
                subsets["ALL except decoys"] = [m["id"] for m in manifest if not m["op"].startswith("decoy:")]
                subsets["ALL"] = [m["id"] for m in manifest]
                batch = run_batch(originals, synth, manifest, cfg, a.rdap, truth, subsets)
        tab = summarize(rows)
        sc = score(rows)
        all_results[variant] = dict(rows=rows, batch=batch, score=sc)
        md += [f"## Variant `{variant}` ({time.time() - t0:.0f}s)", ""]
        for level in LEVELS:
            s = sc[level]
            md += [
                f"{level}: attach correct {s['attach_ok']}/{s['attach_n']}, negatives correct "
                f"{s['new_ok']}/{s['new_n']}, wrong attaches {s['wrong']}",
                "",
            ]
        for level in LEVELS:
            md += [table_md(tab, level), ""]
        decoys = [r for r in rows if r["op"].startswith("decoy:")]
        if decoys:
            md += ["Decoys (copy of B + one rare value of A): single-mode link to A's group (score > 0)", ""]
            per = collections.defaultdict(lambda: [0, 0])
            for r in decoys:
                for level in LEVELS:
                    per[(r["op"], level)][0] += r[level + "_bridge_score"] > 0
                    per[(r["op"], level)][1] += 1
            md += ["| decoy type | campaign: linked to A | tooling: linked to A |", "|---|---|---|"]
            for op in dict.fromkeys(r["op"] for r in decoys):
                c, t = per[(op, "campaign")], per[(op, "tooling")]
                md.append(f"| {op} | {c[0]}/{c[1]} | {t[0]}/{t[1]} |")
            md.append("")
        if batch:
            md += [
                "Batch mode (all records of the operator added at once): original truth groups merged",
                "",
                "| subset | campaign merges | of which wrong under manual truth | tooling merges | negatives grouped with known items (c/t) |",
                "|---|---|---|---|---|",
            ]
            for name, res in batch.items():
                fmt = lambda lv: "; ".join("+".join(g) for g in res[lv]["merges"]) or "none"
                fm = "; ".join("+".join(g) for g in res["campaign"]["merges_manual"]) or "none"
                md.append(
                    f"| {name} | {fmt('campaign')} | {fm} | {fmt('tooling')} | "
                    f"{res['campaign']['negatives_grouped']}/{res['tooling']['negatives_grouped']} |"
                )
            md.append("")
        print(f"{variant}: done in {time.time() - t0:.0f}s " + json.dumps(sc), flush=True)
    if len(all_results) > 1:
        md = comparison_md(all_results) + [""] + md
    print("\n".join(md if len(all_results) > 1 else md), flush=True)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(all_results, fh, ensure_ascii=False, indent=1, default=str)


if __name__ == "__main__":
    main()
