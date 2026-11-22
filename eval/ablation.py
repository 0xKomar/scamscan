"""Which relation families actually matter? Leave-one-family-out, a minimal model, and decisiveness.

  .venv/bin/python eval/ablation.py --external FEATURES_DIR EXPECTED_JSON [--sample FEATURES_DIR TRUTH_JSON]
                                    [--rdap FILE] [--data ROOT] [--out eval/ablation_report.md]

For every family F (and for a few hand-picked minimal models) the engine is rebuilt
with F removed and scored on:
  external: pairwise precision/recall at campaign and operator level against the
            expected grouping (items marked unsure are skipped), and the number of
            groups that mix phishing or genuine pages with scams;
  sample:   leave-one-out at campaign level (identifier truth).
It also reports, on the full model, how often each family is decisive for a link:
the link would fall below the threshold (or disappear) without that family.
"""

from __future__ import annotations

import argparse
import collections
import copy
import json
import os
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ftf.graph import (  # noqa: E402  imported after sys.path setup
    Config,
    Corpus,
    assign,
    build_graph,
    edge_at,
    enrich_generic,
    enrich_with_rdap,
    load_items,
    merge_visual_hashes,
)

CONFIG = os.path.join(ROOT, "config", "relations.toml")


def without(cfg: Config, drop: set[str]) -> Config:
    c = copy.copy(cfg)
    c.families = {k: v for k, v in cfg.families.items() if k not in drop}
    c.type_to_family = {t: f for t, f in cfg.type_to_family.items() if f not in drop}
    return c


def load(features: str, rdap: str | None, data: str | None, cfg: Config) -> list:
    items = load_items(features)
    enrich_with_rdap(items, rdap)
    enrich_generic(items, data)
    merge_visual_hashes(items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12))
    return items


def external_scores(items, cfg, expected) -> dict:
    corpus = Corpus(items, cfg)
    out = {}
    for level in ("campaign", "operator"):
        g = build_graph(corpus, level)
        group_of = {m: n for n, grp in enumerate(g.groups) if len(grp) > 1 for m in grp}
        sure = [i for i, v in expected.items() if not v.get("unsure") and i in corpus.items]
        tp = fp = fn = 0
        for n, a in enumerate(sure):
            for b in sure[n + 1 :]:
                pred = a in group_of and group_of.get(a) == group_of.get(b)
                true = expected[a][level] == expected[b][level]
                tp += pred and true
                fp += pred and not true
                fn += true and not pred
        neg = sum(
            1
            for grp in g.groups
            if len(grp) > 1
            and any(str(expected.get(m, {}).get("bucket")) in ("3", "4") for m in grp)
            and any(str(expected.get(m, {}).get("bucket")) not in ("3", "4") for m in grp)
        )
        out[level] = dict(p=tp / max(tp + fp, 1), r=tp / max(tp + fn, 1), fp=fp, neg_mixed=neg)
    return out


def sample_loo(items, cfg, truth) -> int:
    corpus = Corpus(items, cfg)
    ids = [i for i in corpus.items if i in truth]
    ok = 0
    cache: dict = {}
    for i in ids:
        rest = [j for j in corpus.items if j != i]
        a = assign(i, build_graph(corpus, "campaign", rest, hit_cache=cache), hit_cache=cache)
        should = {j for j in rest if truth.get(j) == truth[i]}
        ok += (
            (a.decision == "new")
            if not should
            else (a.decision != "new" and set(a.group) <= should and bool(set(a.group) & should))
        )
    return ok


def decisiveness(items, cfg) -> collections.Counter:
    """On the full model: for each linked campaign edge, which families are necessary."""
    corpus = Corpus(items, cfg)
    g = build_graph(corpus, "campaign")
    counts = collections.Counter()
    for e in g.edges:
        if not e.linked:
            continue
        counts["_links"] += 1
        for fam in {h.family for h in e.hits if h.contribution > 0}:
            hits = [h for h in e.hits if h.family != fam]
            e2 = edge_at(corpus.items[e.a], corpus.items[e.b], "campaign", corpus, hits)
            if not e2.linked:
                counts[fam] += 1
    return counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--external", nargs=2, required=True, metavar=("FEATURES", "EXPECTED"))
    ap.add_argument("--sample", nargs=2, metavar=("FEATURES", "TRUTH"))
    ap.add_argument("--rdap")
    ap.add_argument("--data")
    ap.add_argument("--out", default=os.path.join(ROOT, "eval", "ablation_report.md"))
    a = ap.parse_args()
    cfg = Config.load(CONFIG)
    expected = json.loads(Path(a.external[1]).read_text(encoding="utf-8"))["items"]
    truth = (
        json.loads(Path(a.sample[1]).read_text(encoding="utf-8"))["campaign"]["by_identifiers"] if a.sample else None
    )
    ext_items = load(a.external[0], a.rdap, None, cfg)
    smp_items = load(a.sample[0], a.rdap, a.data, cfg) if a.sample else None

    def score(c: Config) -> dict:
        r = external_scores(ext_items, c, expected)
        if smp_items:
            r["sample_loo"] = sample_loo(smp_items, c, truth)
        return r

    base = score(cfg)
    rows = [(fam, score(without(cfg, {fam}))) for fam in sorted(cfg.families)]
    identifiers = {f for f, x in cfg.families.items() if x.identifier}
    minimal_sets = {
        "identifiers only": identifiers,
        "identifiers + own domain + exact copies": identifiers
        | {"shared_domain", "same_copy", "shared_page_assets", "near_identical_text"},
        "+ visuals and creative text": identifiers
        | {
            "shared_domain",
            "same_copy",
            "shared_page_assets",
            "near_identical_text",
            "shared_visuals",
            "reused_image",
            "creative_text",
        },
        "+ kit families (no corroboration)": {f for f, x in cfg.families.items() if not x.corroboration_only},
    }
    minimal = [(name, score(without(cfg, set(cfg.families) - keep))) for name, keep in minimal_sets.items()]
    dec = decisiveness(ext_items, cfg)
    dec_s = decisiveness(smp_items, cfg) if smp_items else collections.Counter()

    def fmt(r):
        c, o = r["campaign"], r["operator"]
        s = f"{c['p']:.2f} / {c['r']:.2f} | {o['p']:.2f} / {o['r']:.2f} | {c['neg_mixed']}+{o['neg_mixed']}"
        return s + (f" | {r['sample_loo']}/13" if "sample_loo" in r else "")

    L = [
        "# Ablation: which relation families matter",
        "",
        "Scores: external campaign P / R | operator P / R | groups mixing negatives (campaign+operator)"
        + (" | sample leave-one-out (campaign)" if smp_items else ""),
        "",
        f"**Full model:** {fmt(base)}",
        "",
        "## Leave one family out (only rows that change something)",
        "",
        "| family removed | campaign P / R | operator P / R | neg. mixed | sample LOO | Δ campaign R | Δ operator P |",
        "|---|---|---|---|---|---|---|",
    ]
    for fam, r in sorted(
        rows,
        key=lambda x: (x[1]["campaign"]["r"] - base["campaign"]["r"]) + (x[1]["operator"]["p"] - base["operator"]["p"]),
    ):
        changed = (
            r["campaign"] != base["campaign"]
            or r["operator"] != base["operator"]
            or r.get("sample_loo") != base.get("sample_loo")
        )
        if not changed:
            continue
        c, o = r["campaign"], r["operator"]
        L.append(
            f"| {fam} | {c['p']:.2f} / {c['r']:.2f} | {o['p']:.2f} / {o['r']:.2f} | "
            f"{c['neg_mixed']}+{o['neg_mixed']} | {r.get('sample_loo', '-')} | "
            f"{c['r'] - base['campaign']['r']:+.2f} | {o['p'] - base['operator']['p']:+.2f} |"
        )
    unchanged = [
        f
        for f, r in rows
        if r["campaign"] == base["campaign"]
        and r["operator"] == base["operator"]
        and r.get("sample_loo") == base.get("sample_loo")
    ]
    L += [
        "",
        f"Removing any of these changes nothing measured ({len(unchanged)}): {', '.join(unchanged)}",
        "",
        "## Minimal models",
        "",
        "| model | scores |",
        "|---|---|",
    ]
    L += [f"| {name} | {fmt(r)} |" for name, r in minimal]
    L += [
        "",
        "## Decisive families (full model, campaign links)",
        "",
        f"A family is decisive for a link when the link disappears without it. Links: external "
        f"{dec['_links']}, sample {dec_s['_links']}.",
        "",
        "| family | external | sample |",
        "|---|---|---|",
    ]
    for fam in sorted(set(dec) | set(dec_s), key=lambda f: -(dec[f] + dec_s[f])):
        if fam != "_links":
            L.append(f"| {fam} | {dec[fam]} | {dec_s[fam]} |")
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
