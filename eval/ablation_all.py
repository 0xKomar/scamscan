"""Family ablation on every dataset we have, plus simple configs and rule-based scorers.

  .venv/bin/python -I eval/ablation_all.py [--scratch DIR] [--data ROOT] [--only ext,sample,...]
        [--mode ablation|compare] [--config extra.toml ...] [--json OUT] [--md OUT]

Datasets (all already converted to feature records):
  ext      113 archive captures, expected grouping: campaign / operator pairwise P/R, groups mixing negatives
  sample   13 organizer items, leave-one-out at campaign level (identifier truth)
  synth    275 perturbed copies of the sample (eval/synth.py): single-mode attach/new at campaign and tooling,
           batch-mode merges / splits of original truth groups
  disc     351 live Meta Ad Library ads: pairwise P/R against the advertiser page (weak label), cross-page
           groups, and two known cases (Cyrillic look-alike casino pages together; genuine XTB page apart
           from its impersonators)
  purino   Purino scam ads: scam-only campaign P/R vs page id; scam / synthetic non-scam mixing
  netlab   netlab-ufrj ads capped at 60 per page: campaign P/R vs page id and vs case study
  pp       PhreshPhish evaluation half, hashed sample (id hash mod 4 == 1, about half of it): false links by class

Mechanics. For each dataset the engine's own pair_hits are computed once with the full config, on
every pair that can reach a link (all pairs for small sets, eval/datasets_eval.candidate_pairs for
large ones). Leaving families out = filtering those hits and re-running edge_at, the chaining guard
and components: removing a family never changes another family's hits, so this equals a fresh run.
A different TOML (--config) gets its own corpus and hits. Rule-based scorers replace edge_at.
Nothing in ftf/ or config/ is modified.
"""

from __future__ import annotations

import argparse
import collections
import copy
import itertools
import json
import os
import pickle
import re
import sys
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "eval"))

from eval_paths import eval_paths  # noqa: E402
from ftf.graph import (  # noqa: E402
    LEVEL_RANK,
    Config,
    Corpus,
    Edge,
    components,
    cut_edges,
    edge_at,
    enrich_generic,
    enrich_with_rdap,
    load_items,
    merge_visual_hashes,
    pair_hits,
)

CONFIG = os.path.join(ROOT, "config", "relations.toml")
CYR = re.compile("[Ѐ-ӿ]")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- variants


def without(cfg: Config, drop: set[str]) -> Config:
    c = copy.copy(cfg)
    c.families = {k: v for k, v in cfg.families.items() if k not in drop}
    c.type_to_family = {t: f for t, f in cfg.type_to_family.items() if f not in drop}
    return c


class Variant:
    """A way to turn pair hits into an edge. cfg_key names the config whose hits it uses."""

    def __init__(self, name: str, cfg_key: str = "full", drop: frozenset = frozenset(), rule=None):
        self.name, self.cfg_key, self.drop, self.rule = name, cfg_key, frozenset(drop), rule

    def edge(self, a, b, level, corpus, hits) -> Edge:
        if self.drop:
            hits = [h for h in hits if h.family not in self.drop]
        if self.rule:
            return self.rule(a, b, level, corpus, hits)
        return edge_at(a, b, level, corpus, hits)


def make_rule(
    strong: set[str],
    copy_fams: set[str],
    need_copies: int = 2,
    min_strength: float = 0.5,
    name: str = "",
    strong_min: float | None = None,
):
    """Link when one strong family matches, or >= need_copies copy families match (each at
    strength >= min_strength, tier <= level, not corroboration-only). Conflict vetoes still apply.
    Edge weight = number of matching signals (so the chaining guard cuts single-signal bridges)."""

    def rule(a, b, level, corpus, hits):
        rank = LEVEL_RANK[level]
        ok = [h for h in hits if not h.corroboration_only and LEVEL_RANK[h.tier] <= rank and h.strength >= min_strength]
        smin = min_strength if strong_min is None else strong_min
        n_strong = sum(h.family in strong and h.strength >= smin for h in ok)
        n_copy = sum(h.family in copy_fams for h in ok)
        vetoed = any(h.veto and level != "page" and rank <= LEVEL_RANK[h.tier] for h in hits)
        linked = (n_strong >= 1 or n_copy >= need_copies) and not vetoed
        w = float(n_strong + n_copy) if linked else 0.0
        fams = [h.family for h in ok]
        return Edge(a.id, b.id, level, w, w, 0.0, 0.0, 0.0, fams, hits)

    rule.__name__ = name
    return rule


# ---------------------------------------------------------------- datasets


class Dataset:
    name = ""
    levels: tuple = ("campaign",)
    big = False

    def __init__(self):
        self.items = []  # list of Item (cfg independent, enriched)
        self.state = {}  # cfg_key -> (corpus, pair -> hits)

    def corpus_for(self, key, cfg, items=None):
        items = self.items if items is None else items
        corpus = Corpus(items, cfg)
        ids = sorted(corpus.items)
        if self.big:
            from eval.datasets_eval import candidate_pairs

            pairs = candidate_pairs(corpus)
        else:
            pairs = itertools.combinations(ids, 2)
        hits = {}
        for a, b in pairs:
            h = pair_hits(corpus.items[a], corpus.items[b], corpus)
            if h:
                hits[(a, b)] = h
        return corpus, hits

    def prepare(self, key, cfg):
        if key not in self.state:
            t = time.time()
            self.state[key] = self.corpus_for(key, cfg)
            log(f"  {self.name}[{key}]: {len(self.state[key][1])} pairs with hits, {time.time() - t:.0f}s")
        return self.state[key]


def graph(corpus, hits, level, v: Variant, ids=None):
    ids = sorted(corpus.items) if ids is None else ids
    idset = set(ids)
    edges = []
    for (a, b), h in hits.items():
        if a in idset and b in idset:
            e = v.edge(corpus.items[a], corpus.items[b], level, corpus, h)
            if e.linked:
                edges.append(e)
    cut_edges(ids, edges, corpus.cfg.guard)
    return components(ids, edges), [e for e in edges if e.linked]


def assign(item_id, groups, corpus, hits, level, v: Variant):
    per = []
    new = corpus.items[item_id]
    for g in groups:
        best = 0.0
        for m in g:
            key = (item_id, m) if item_id < m else (m, item_id)
            h = hits.get(key)
            if not h:
                continue
            best = max(best, v.edge(new, corpus.items[m], level, corpus, h).weight)
        per.append((best, g))
    per.sort(key=lambda x: -x[0])
    if not per or per[0][0] <= 0:
        return "new", None
    second = per[1][0] if len(per) > 1 else 0.0
    if second > 0 and per[0][0] - second < corpus.cfg.thresholds["ambiguity_margin"]:
        return "ambiguous", per[0][1]
    return "attach", per[0][1]


def pairwise(groups, labels: dict, ids=None):
    """Pairwise P/R of predicted groups against labels (None labels skipped)."""
    lab = {i: lb for i, lb in labels.items() if lb is not None and (ids is None or i in ids)}
    tp = fp = 0
    for g in groups:
        c = collections.Counter(lab[m] for m in g if m in lab)
        n = sum(c.values())
        same = sum(x * (x - 1) // 2 for x in c.values())
        tp += same
        fp += n * (n - 1) // 2 - same
    pos = sum(x * (x - 1) // 2 for x in collections.Counter(lab.values()).values())
    return dict(p=round(tp / max(tp + fp, 1), 3), r=round(tp / max(pos, 1), 3), fp=fp)


class Ext(Dataset):
    name, levels = "ext", ("campaign", "operator")

    def __init__(self, feats, expected, rdap, cfg):
        super().__init__()
        self.items = load_items(feats)
        enrich_with_rdap(self.items, rdap)
        enrich_generic(self.items, None)
        merge_visual_hashes(
            self.items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12)
        )
        self.exp = json.loads(Path(expected).read_text(encoding="utf-8"))["items"]

    def score(self, key, cfg, v):
        corpus, hits = self.prepare(key, cfg)
        out = {}
        sure = {i for i, x in self.exp.items() if not x.get("unsure") and i in corpus.items}
        for level in self.levels:
            groups, _ = graph(corpus, hits, level, v)
            r = pairwise(groups, {i: self.exp[i][level] for i in sure})
            neg = sum(
                1
                for g in groups
                if len(g) > 1
                and any(str(self.exp.get(m, {}).get("bucket")) in ("3", "4") for m in g)
                and any(str(self.exp.get(m, {}).get("bucket")) not in ("3", "4") for m in g)
            )
            out[level] = dict(p=r["p"], r=r["r"], neg=neg)
        return out


class Sample(Dataset):
    name = "sample"

    def __init__(self, feats, truth, rdap, data, cfg):
        super().__init__()
        self.items = load_items(feats)
        enrich_with_rdap(self.items, rdap)
        enrich_generic(self.items, data)
        merge_visual_hashes(
            self.items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12)
        )
        self.truth = json.loads(Path(truth).read_text(encoding="utf-8"))["campaign"]["by_identifiers"]

    def score(self, key, cfg, v):
        corpus, hits = self.prepare(key, cfg)
        ok = 0
        ids = [i for i in corpus.items if i in self.truth]
        for i in ids:
            rest = [j for j in sorted(corpus.items) if j != i]
            groups, _ = graph(corpus, hits, "campaign", v, rest)
            d, g = assign(i, groups, corpus, hits, "campaign", v)
            should = {j for j in rest if self.truth.get(j) == self.truth[i]}
            ok += (d == "new") if not should else (d != "new" and set(g) <= should and bool(set(g) & should))
        # all 13 grouped together vs truth
        groups, _ = graph(corpus, hits, "campaign", v)
        return dict(loo=ok, n=len(ids), pr=pairwise(groups, self.truth))


class Synth(Dataset):
    name, levels = "synth", ("campaign", "tooling")

    def __init__(self, feats, synth_dir, truth, rdap, cfg):
        super().__init__()
        tr = json.loads(Path(truth).read_text(encoding="utf-8"))
        self.truth = {"campaign": tr["campaign"]["by_identifiers"], "tooling": tr["tooling"]["manual"]}
        self.manifest = json.loads(Path(os.path.join(synth_dir, "manifest.json")).read_text(encoding="utf-8"))["items"]
        originals = load_items(feats)
        self.orig_ids = sorted(it.id for it in originals)
        synth = {it.id: it for it in load_items(os.path.join(synth_dir, "records"))}

        def build(items):
            items = copy.deepcopy(items)
            enrich_with_rdap(items, rdap)
            enrich_generic(items, None)
            merge_visual_hashes(items, cfg.scoring["phash_max_distance"])
            return items

        self.single = {m["id"]: build([*originals, synth[m["id"]]]) for m in self.manifest}
        self.items = build(originals + [synth[m["id"]] for m in self.manifest])  # batch ALL

    def prepare(self, key, cfg):
        if key not in self.state:
            t = time.time()
            single = {k: self.corpus_for(key, cfg, items) for k, items in self.single.items()}
            self.state[key] = (single, self.corpus_for(key, cfg))
            log(f"  synth[{key}]: {time.time() - t:.0f}s")
        return self.state[key]

    def score(self, key, cfg, v):
        single, (bc, bh) = self.prepare(key, cfg)
        res = {}
        per_op = collections.defaultdict(collections.Counter)
        for level in self.levels:
            t = self.truth[level]
            c = collections.Counter()
            for m in self.manifest:
                corpus, hits = single[m["id"]]
                groups, _ = graph(corpus, hits, level, v, self.orig_ids)
                d, g = assign(m["id"], groups, corpus, hits, level, v)
                members = {i for i in self.orig_ids if m["origin"] and t.get(i) == t.get(m["origin"])}
                if d == "ambiguous":
                    o = "ambiguous"
                elif m["expected"] == "new":
                    o = "ok_new" if d == "new" else "wrong"
                elif d == "new":
                    o = "false_new"
                else:
                    o = "ok_attach" if set(g) & members else "wrong"
                c[o] += 1
                op = "decoy" if m["op"].startswith("decoy") else m["op"]
                per_op[op][(level, o in ("ok_attach", "ok_new"))] += 1
            groups, _ = graph(bc, bh, level, v)
            orig = set(self.orig_ids)
            merges = sum(1 for g in groups if len({t[x] for x in g if x in orig}) >= 2)
            where = {m: n for n, g in enumerate(groups) for m in g}
            by = collections.defaultdict(set)
            for i in orig:
                by[t[i]].add(where[i])
            splits = sum(len(s) > 1 for s in by.values())
            negs = sum(
                1 for g in groups for x in g if x.startswith("neg_") and any(not y.startswith("neg_") for y in g)
            )
            res[level] = dict(
                attach=c["ok_attach"],
                new=c["ok_new"],
                wrong=c["wrong"],
                amb=c["ambiguous"],
                merges=merges,
                splits=splits,
                neg_grouped=negs,
            )
        res["per_op"] = {op: {f"{lv}": cnt[(lv, True)] for lv in self.levels} for op, cnt in per_op.items()}
        return res


class Disc(Dataset):
    name, levels, big = "disc", ("campaign", "operator"), True
    XTB_GENUINE = "155747967133"
    XTB_FAKES = frozenset(
        {"1425219947347281", "1491090240744904", "1362594040281560", "1391118174091875", "1496131253573437"}
    )

    def __init__(self, feats, cfg):
        super().__init__()
        self.items = load_items(feats)
        enrich_generic(self.items, None)
        merge_visual_hashes(
            self.items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12)
        )
        self.page = {
            it.id: min(it.features.get("ad_library_page_id", {None}) - {None}, default=None) for it in self.items
        }
        self.pname = {it.id: min(it.features.get("ad_library_page_name", {""}), default="") for it in self.items}
        self.cyr = {i for i, n in self.pname.items() if CYR.search(n)}

    def score(self, key, cfg, v):
        corpus, hits = self.prepare(key, cfg)
        out = {}
        for level in self.levels:
            groups, _ = graph(corpus, hits, level, v)
            r = pairwise(groups, self.page)
            g_of = {m: n for n, g in enumerate(groups) for m in g}
            cyr_groups = collections.Counter(g_of[i] for i in self.cyr)
            cyr_pages_by_group = collections.defaultdict(set)
            for i in self.cyr:
                cyr_pages_by_group[g_of[i]].add(self.page[i])
            xtb = {g_of[i] for i, p in self.page.items() if p == self.XTB_GENUINE}
            xtb_bad = sum(1 for i, p in self.page.items() if p in self.XTB_FAKES and g_of[i] in xtb)
            cross = [sorted({self.pname[m] for m in g}) for g in groups if len({self.page[m] for m in g}) > 1]
            out[level] = dict(
                p=r["p"],
                r=r["r"],
                cyr_groups=len(cyr_groups),
                cyr_max_pages=max((len(s) for s in cyr_pages_by_group.values()), default=0),
                xtb_merged=xtb_bad,
                cross_groups=len(cross),
                cross=cross,
            )
        return out


class Purino(Dataset):
    name, big = "purino", True

    def __init__(self, feats, cfg):
        super().__init__()
        from eval.datasets_eval import load as dload

        items, extras = dload([feats], None, set(), None, None, set())
        enrich_generic(items, None)
        merge_visual_hashes(items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12))
        self.items = items
        self.label = {i: e.get("label") for i, e in extras.items()}
        self.page = {it.id: min(it.features.get("ad_library_page_id", {None}) - {None}, default=None) for it in items}
        self.scam = sorted(i for i in self.page if self.label.get(i) == "scam")
        self.scam_items = [it for it in items if self.label.get(it.id) == "scam"]
        self.state_scam = {}

    def score(self, key, cfg, v):
        corpus, hits = self.prepare(key, cfg)
        if key not in self.state_scam:
            self.state_scam[key] = self.corpus_for(key, cfg, self.scam_items)
        sc, sh = self.state_scam[key]
        groups, _ = graph(sc, sh, "campaign", v)
        r = pairwise(groups, {i: self.page[i] for i in self.scam})
        groups_all, _ = graph(corpus, hits, "campaign", v)
        mixed = sum(1 for g in groups_all if len({self.label[m] for m in g}) > 1)
        return dict(p=r["p"], r=r["r"], mixed=mixed)


class Netlab(Dataset):
    name, big = "netlab", True

    def __init__(self, feats, cfg):
        super().__init__()
        from eval.datasets_eval import load as dload

        items, extras = dload([feats], None, set(), None, None, set())
        enrich_generic(items, None)
        merge_visual_hashes(items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12))
        self.items = items
        self.case = {i: e.get("case") for i, e in extras.items()}
        self.page = {it.id: min(it.features.get("ad_library_page_id", {None}) - {None}, default=None) for it in items}

    def score(self, key, cfg, v):
        corpus, hits = self.prepare(key, cfg)
        groups, _ = graph(corpus, hits, "campaign", v)
        rp, rc = pairwise(groups, self.page), pairwise(groups, {i: self.case.get(i) for i in corpus.items})
        return dict(p_page=rp["p"], r_page=rp["r"], p_case=rc["p"], r_case=rc["r"])


class PP(Dataset):
    name, levels, big = "pp", ("campaign", "operator"), True

    def __init__(self, feats, html_root, cfg, split_mod=4):
        super().__init__()
        from eval.datasets_eval import load as dload

        items, extras = dload([feats], html_root, set(), None, split_mod, {1})
        enrich_generic(items, html_root)
        merge_visual_hashes(items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12))
        self.items = items
        self.meta = {it.id: (extras[it.id].get("label"), extras[it.id].get("target"), it.domain) for it in items}

    def score(self, key, cfg, v):
        corpus, hits = self.prepare(key, cfg)
        out = {}
        for level in self.levels:
            groups, edges = graph(corpus, hits, level, v)
            cls = collections.Counter()
            for e in edges:
                (la, ta, da), (lb, tb, db) = self.meta[e.a], self.meta[e.b]
                if la == lb == "benign":
                    c = "bb_same" if da == db else "bb_other"
                elif la != lb:
                    c = "b_phish"
                else:
                    c = "pp_same" if ta == tb else "pp_other"
                cls[c] += 1
            mixed = sum(1 for g in groups if len({self.meta[m][0] for m in g}) > 1)
            out[level] = dict(
                bb_other=cls["bb_other"],
                b_phish=cls["b_phish"],
                pp_other=cls["pp_other"],
                pp_same=cls["pp_same"],
                mixed_groups=mixed,
                largest=max((len(g) for g in groups), default=0),
            )
        return out


# ---------------------------------------------------------------- formatting


def cell(ds: str, r: dict) -> str:
    if ds == "ext":
        c, o = r["campaign"], r["operator"]
        return f"{c['p']:.2f}/{c['r']:.2f} · {o['p']:.2f}/{o['r']:.2f}" + (
            f" ·neg{c['neg']}+{o['neg']}" if c["neg"] + o["neg"] else ""
        )
    if ds == "sample":
        return f"{r['loo']}/{r['n']} · {r['pr']['p']:.2f}/{r['pr']['r']:.2f}"
    if ds == "synth":
        c, t = r["campaign"], r["tooling"]
        return (
            f"c {c['attach']}+{c['new']} w{c['wrong']} · t {t['attach']}+{t['new']} w{t['wrong']}"
            f" · b {c['merges']}/{c['splits']}/{c['neg_grouped']}"
        )
    if ds == "disc":
        c, o = r["campaign"], r["operator"]
        return (
            f"{c['p']:.2f}/{c['r']:.2f} · cyr {c['cyr_groups']}g · xtb {c['xtb_merged']}/{o['xtb_merged']}"
            f" · x{c['cross_groups']}"
        )
    if ds == "purino":
        return f"{r['p']:.2f}/{r['r']:.2f} · mix {r['mixed']}"
    if ds == "netlab":
        return f"{r['p_page']:.2f}/{r['r_page']:.2f} · case {r['p_case']:.2f}/{r['r_case']:.2f}"
    if ds == "pp":
        c, o = r["campaign"], r["operator"]
        return f"{c['bb_other']}/{c['b_phish']}/{c['pp_other']} ({c['pp_same']}) · op {o['bb_other']}/{o['b_phish']}"
    return json.dumps(r)


LEGEND = """Cells per dataset:
- ext: campaign P/R · operator P/R (·negN+M = groups mixing phishing/genuine pages with scams, shown when > 0)
- sample: leave-one-out correct/13 · batch campaign pairwise P/R
- synth: campaign `c attach_ok+new_ok wWrong` (of 239 attach + 36 new) · tooling same · batch ALL campaign `merges/splits/negatives grouped`
- disc: campaign pairwise P/R vs advertiser page · Cyrillic casino ads in N campaign groups (1 = together) · XTB impersonator ads in the genuine XTB group (campaign/operator) · groups spanning >1 page
- purino: scam-only campaign P/R vs page id · campaign groups mixing scam and synthetic non-scam
- netlab: campaign P/R vs page id · vs case study
- pp: campaign links benign–other-site / benign–phish / phish–other-target (phish–same-target) · operator benign–other / benign–phish"""


def strip(r):
    """Drop bulky detail before comparing two results."""
    r = copy.deepcopy(r)
    for lv in ("campaign", "operator"):
        if isinstance(r.get("disc"), dict) and lv in r["disc"]:
            r["disc"][lv].pop("cross", None)
    if "synth" in r:
        r["synth"].pop("per_op", None)
    return r


# ---------------------------------------------------------------- main

FAMILY_GROUPS = {
    "page tier (all)": {
        "same_landing",
        "shared_page_assets",
        "shared_visuals",
        "same_copy",
        "same_layout",
        "similar_html",
        "near_identical_text",
    },
    "exact-copy content": {
        "shared_page_assets",
        "shared_visuals",
        "same_copy",
        "near_identical_text",
        "similar_html",
        "same_layout",
        "reused_image",
        "creative_text",
    },
    "text families": {"same_copy", "near_identical_text", "creative_text", "narrative", "narrative_entities"},
    "identifiers": {"same_landing", "tracker_campaign", "ad_page", "ad_creative", "ad_account", "operator_account"},
    "operator non-identifiers": {"shared_backend_host", "tracking_vocabulary", "affiliate_keys"},
    "tooling / kit": {
        "kit_template",
        "backend_shape",
        "kit_paths",
        "kit_runtime",
        "page_structure",
        "dom_skeleton",
        "reused_image",
    },
    "infrastructure (RDAP)": {"registrar_ns", "registration_batch"},
    "ad-only families": {"ad_page", "ad_creative", "creative_text", "ad_display", "ad_cta", "media_provenance"},
    "offer names": {"same_offer"},
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--scratch",
        default=os.environ.get("FTF_SCRATCH"),
        help="old-layout scratch folder; default: $FTF_EVAL_DATA (<repo>/data/eval) via eval/eval_paths.py",
    )
    ap.add_argument("--data", help="organizer data root (read only) for the 13-item sample")
    ap.add_argument("--only", default="ext,sample,synth,disc,purino,netlab,pp")
    ap.add_argument("--mode", default="ablation", choices=("ablation", "compare"))
    ap.add_argument("--config", action="append", default=[], help="extra TOML(s) to compare with the full model")
    ap.add_argument("--json")
    ap.add_argument("--md")
    ap.add_argument("--cache", help="pickle of loaded datasets (speeds up reruns)")
    a = ap.parse_args()
    t0 = time.time()
    cfgs = {"full": Config.load(CONFIG)}
    for path in a.config:
        cfgs[os.path.splitext(os.path.basename(path))[0]] = Config.load(path)
    full = cfgs["full"]
    only = a.only.split(",")
    P = eval_paths(a.scratch)
    datasets = {}
    if a.cache and os.path.exists(a.cache):
        with open(a.cache, "rb") as fh:
            datasets = {k: v for k, v in pickle.load(fh).items() if k in only}
        for d in datasets.values():
            d.state = {}
            if hasattr(d, "state_scam"):
                d.state_scam = {}
    loaders = {
        "ext": lambda: Ext(
            P["ext"], P["expected"], P["rdap"], full
        ),
        "sample": lambda: Sample(
            os.path.join(ROOT, "out/features"),
            os.path.join(ROOT, "eval/truth.json"),
            P["rdap"],
            a.data,
            full,
        ),
        "synth": lambda: Synth(
            os.path.join(ROOT, "out/features"),
            P["synth"],
            os.path.join(ROOT, "eval/truth.json"),
            P["rdap"],
            full,
        ),
        "disc": lambda: Disc(os.path.join(ROOT, "data/discover/features"), full),
        "purino": lambda: Purino(os.path.join(P["ds"], "purino_feats"), full),
        "netlab": lambda: Netlab(os.path.join(P["ds"], "netlab60"), full),
        "pp": lambda: PP(os.path.join(P["ds"], "pp_eval"), os.path.join(ROOT, "data/phreshphish/html"), full),
    }
    for k in only:
        if k not in datasets:
            log(f"loading {k} ...")
            datasets[k] = loaders[k]()
    if a.cache and not os.path.exists(a.cache):
        with open(a.cache, "wb") as fh:
            pickle.dump(datasets, fh)
    log(f"loaded in {time.time() - t0:.0f}s")

    corr = {f for f, x in full.families.items() if x.corroboration_only}
    variants = [Variant("full")]
    if a.mode == "ablation":
        variants += [Variant(f"−{f}", drop={f}) for f in sorted(full.families)]
        variants += [Variant(f"−[{g}]", drop=fs & set(full.families)) for g, fs in FAMILY_GROUPS.items()]
        variants.append(Variant("−[corroboration-only (all)]", drop=corr))
        variants.append(
            Variant("−[all tier tooling]", drop={f for f, x in full.families.items() if x.tier == "tooling"})
        )
    else:
        for key in cfgs:
            if key != "full":
                variants.append(Variant(key, cfg_key=key))
        variants += rule_variants(full)
        if "relations_simple" in cfgs:
            variants += simple_rule_variants()

    results = {}
    for v in variants:
        t = time.time()
        results[v.name] = {}
        for k, d in datasets.items():
            results[v.name][k] = d.score(v.cfg_key, cfgs[v.cfg_key], v)
        log(f"{v.name}: {time.time() - t:.0f}s  " + " | ".join(cell(k, results[v.name][k]) for k in datasets))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(results, fh, ensure_ascii=False, indent=1)
    base = strip(results["full"])
    L = [
        f"# ablation_all ({a.mode})",
        "",
        LEGEND,
        "",
        "| variant | " + " | ".join(datasets) + " |",
        "|---|" + "---|" * len(datasets),
    ]
    for name, r in results.items():
        sr = strip(r)
        changed = [k for k in datasets if sr[k] != base[k]]
        if name != "full" and a.mode == "ablation" and not changed:
            continue
        L.append(
            f"| {name} | "
            + " | ".join(("**" + cell(k, r[k]) + "**") if k in changed else cell(k, r[k]) for k in datasets)
            + " |"
        )
    if a.mode == "ablation":
        unchanged = [n for n, r in results.items() if n != "full" and strip(r) == base]
        L += ["", f"No change on any dataset ({len(unchanged)}): " + ", ".join(unchanged)]
    if a.md:
        with open(a.md, "w", encoding="utf-8") as fh:
            fh.write("\n".join(L) + "\n")
    print("\n".join(L))


def rule_variants(full: Config) -> list[Variant]:
    ids = {f for f, x in full.families.items() if x.identifier}
    copy_core = {
        "shared_page_assets",
        "shared_visuals",
        "same_copy",
        "near_identical_text",
        "similar_html",
        "same_layout",
        "creative_text",
        "reused_image",
    }
    kit = {"kit_template", "backend_shape", "kit_paths", "kit_runtime", "page_structure"}
    return [
        Variant("rule A: id or domain or 2 copies", rule=make_rule(ids | {"shared_domain"}, copy_core)),
        Variant(
            "rule B: A + assets strong",
            rule=make_rule(ids | {"shared_domain", "shared_page_assets"}, copy_core - {"shared_page_assets"}),
        ),
        Variant(
            "rule C: B + backend host strong",
            rule=make_rule(
                ids | {"shared_domain", "shared_page_assets", "shared_backend_host"}, copy_core - {"shared_page_assets"}
            ),
        ),
        Variant(
            "rule D: C + kit/offer as copies",
            rule=make_rule(
                ids | {"shared_domain", "shared_page_assets", "shared_backend_host"},
                (copy_core - {"shared_page_assets"}) | kit | {"same_offer", "affiliate_keys", "tracking_vocabulary"},
            ),
        ),
    ]


def simple_rule_variants() -> list[Variant]:
    """Rules over the families of eval/proposals/relations_simple.toml."""
    strong = {
        "same_landing",
        "campaign_id",
        "operator_id",
        "shared_domain",
        "shared_page_assets",
        "shared_visuals",
        "shared_backend_host",
        "creative_text",
        "reused_image",
        "same_kit",
    }
    weak = {"same_copy", "near_identical_text", "same_offer"}
    return [
        Variant(
            "rule E (simple families): one strong signal or 2 weak", "relations_simple", rule=make_rule(strong, weak)
        ),
        Variant(
            "rule F: E, visuals weak",
            "relations_simple",
            rule=make_rule(strong - {"shared_visuals"}, weak | {"shared_visuals"}),
        ),
        Variant("rule G: E, strength >= 0.3", "relations_simple", rule=make_rule(strong, weak, min_strength=0.3)),
        Variant(
            "rule H: one strong signal (rarity >= 0.9) or any 2 signals (>= 0.3)",
            "relations_simple",
            rule=make_rule(strong, strong | weak, min_strength=0.3, strong_min=0.9),
        ),
        Variant(
            "rule I: H with strong rarity >= 0.8",
            "relations_simple",
            rule=make_rule(strong, strong | weak, min_strength=0.3, strong_min=0.8),
        ),
        Variant(
            "rule J: one strong signal (>= 0.9) or 2 weak (>= 0.5)",
            "relations_simple",
            rule=make_rule(strong, weak, min_strength=0.5, strong_min=0.9),
        ),
        Variant(
            "rule K: one strong signal (>= 0.9) or any 2 signals (>= 0.5)",
            "relations_simple",
            rule=make_rule(strong, strong | weak, min_strength=0.5, strong_min=0.9),
        ),
    ]


if __name__ == "__main__":
    main()
