"""Run the evidence-graph engine on thousands of dataset records and score it.

  .venv/bin/python -I eval/datasets_eval.py FEATURES_DIR [FEATURES_DIR ...] --out FILE.json
        [--data HTML_ROOT] [--background common_values.json] [--drop TYPE,TYPE]
        [--select SUBSTR] [--split-mod K --split-keep R,R] [--label-key extra.case]

The engine's build_graph compares every pair of items, which is too slow for a
few thousand records in pure Python. This harness runs the same engine
functions (pair_hits, edge_at, the chaining guard, components) only on pairs
that can possibly reach a link: pairs sharing a scored, non-common feature
value (including merged visual ids), pairs whose text cosine reaches the
lowest edge-creating text floor, and pairs whose HTML TLSH similarity reaches
the similar_html floor. Every other pair has no primary evidence, so its edge
weight is 0 at every level and the groups are identical to a full run
(checked on the 113-item external set with --check).

Output: per level, groups (members), singletons, cut bridges, in the graph.json
shape eval/external_check.py reads, plus label-purity numbers when the records
carry a label (extra.<key>).
"""

from __future__ import annotations

import argparse
import collections
import itertools
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ftf import graph  # noqa: E402
from ftf.graph import (  # noqa: E402
    LEVELS,
    Config,
    Corpus,
    apply_chaining_guard,
    components,
    edge_at,
    enrich_generic,
    load_items,
    merge_visual_hashes,
    pair_hits,
)


def load(
    dirs: list[str],
    data_root: str | None,
    drop: set[str],
    select: str | None,
    split_mod: int | None,
    split_keep: set[int],
    where: dict | None = None,
) -> tuple[list, dict]:
    items, extras = [], {}
    for d in dirs:
        for name in os.listdir(d):
            if name.endswith(".json"):
                with open(os.path.join(d, name), encoding="utf-8") as fh:
                    rec = json.load(fh)
                if isinstance(rec, dict) and "id" in rec:
                    extras[rec["id"]] = rec.get("extra") or {}
        for it in load_items(d):
            if where and any(str(extras.get(it.id, {}).get(k)) != v for k, v in where.items()):
                continue
            if select and select not in it.id:
                continue
            if split_mod and (int(_sha(it.id), 16) % split_mod) not in split_keep:
                continue
            for t in drop:
                it.features.pop(t, None)
            items.append(it)
    return items, extras


def _sha(s: str) -> str:
    import hashlib

    return hashlib.sha256(s.encode()).hexdigest()[:8]


def candidate_pairs(corpus: Corpus) -> set[tuple[str, str]]:
    cfg = corpus.cfg
    index = collections.defaultdict(list)
    for it in corpus.items.values():
        for t, vals in it.features.items():
            if t not in cfg.type_to_family:
                continue
            for v in vals:
                if not corpus.is_common(t, v):
                    index[(t, v)].append(it.id)
    pairs = set()
    for ids in index.values():
        if len(ids) > 1:
            for a, b in itertools.combinations(sorted(ids), 2):
                pairs.add((a, b))
    n_shared = len(pairs)
    # text: lowest floor of a text family that can create an edge
    floors = [
        f.floor
        for f in cfg.families.values()
        if f.kind == "similarity" and f.source == "text" and not f.corroboration_only
    ]
    if floors and corpus.sim.vec:
        from scipy import sparse

        ids = sorted(corpus.sim.vec)
        vocab = {}
        rows, cols, vals = [], [], []
        for r, iid in enumerate(ids):
            for w, x in corpus.sim.vec[iid].items():
                rows.append(r)
                cols.append(vocab.setdefault(w, len(vocab)))
                vals.append(x)
        m = sparse.csr_matrix((vals, (rows, cols)), shape=(len(ids), len(vocab)))
        thr = min(floors) - 1e-6
        for start in range(0, len(ids), 500):
            block = (m[start : start + 500] @ m.T).tocoo()
            for r, c, v in zip(block.row, block.col, block.data, strict=True):
                a, b = ids[start + r], ids[c]
                if a < b and v >= thr:
                    pairs.add((a, b))
    n_text = len(pairs) - n_shared
    tl = [
        f.floor
        for f in cfg.families.values()
        if f.kind == "similarity" and f.source == "tlsh" and not f.corroboration_only
    ]
    hashed = [(it.id, it.html_tlsh) for it in corpus.items.values() if it.html_tlsh]
    if tl and hashed:
        from ftf.generic import tlsh_similarity

        for (a, ha), (b, hb) in itertools.combinations(hashed, 2):
            if tlsh_similarity(ha, hb) >= tl[0]:
                pairs.add((a, b) if a < b else (b, a))
    print(
        f"candidate pairs: {n_shared} share a value, +{n_text} text, +{len(pairs) - n_shared - n_text} TLSH",
        file=sys.stderr,
    )
    return pairs


def build_levels(corpus: Corpus, pairs: set[tuple[str, str]]) -> dict:
    ids = list(corpus.items)
    cache = {p: pair_hits(corpus.items[p[0]], corpus.items[p[1]], corpus) for p in pairs}
    out = {}
    for level in LEVELS:
        edges = []
        for (a, b), hits in cache.items():
            e = edge_at(corpus.items[a], corpus.items[b], level, corpus, hits)
            if e.linked or e.hits:
                edges.append(e)
        cut = apply_chaining_guard(ids, edges, corpus.cfg.guard.get("bridge_min_weight", 0.0))
        groups = components(ids, edges)
        linked = [e for e in edges if e.linked]
        fam_count = collections.Counter()
        for e in linked:
            rank = LEVELS.index(level)
            for h in e.hits:
                if h.contribution > 0 and not h.corroboration_only and LEVELS.index(h.tier) <= rank:
                    fam_count[h.family] += 1
        out[level] = dict(
            groups=[dict(id=f"{level[0].upper()}-{n + 1:04d}", members=g) for n, g in enumerate(groups) if len(g) > 1],
            singletons=[g[0] for g in groups if len(g) == 1],
            cut_by_guard=[dict(a=e.a, b=e.b, weight=e.weight) for e in cut],
            n_linked_edges=len(linked),
            linking_families=dict(fam_count.most_common()),
            linked_edges=[
                dict(
                    a=e.a,
                    b=e.b,
                    weight=e.weight,
                    families=sorted({h.family for h in e.hits if h.contribution > 0}),
                    values=[v for h in e.hits for v in h.values][:4],
                )
                for e in linked[:50000]
            ],
        )
    return out


def purity(levels: dict, labels: dict[str, str]) -> dict:
    """Pairwise precision/recall against a label, and groups mixing labels."""
    res = {}
    lab_ids = [i for i in labels if labels[i] is not None]
    for level, lv in levels.items():
        group_of = {m: g["id"] for g in lv["groups"] for m in g["members"]}
        tp = fp = 0
        for g in lv["groups"]:
            ls = collections.Counter(labels.get(m) for m in g["members"] if labels.get(m) is not None)
            n = sum(ls.values())
            same = sum(c * (c - 1) // 2 for c in ls.values())
            tp += same
            fp += n * (n - 1) // 2 - same
        by_label = collections.Counter(labels[i] for i in lab_ids)
        pos = sum(c * (c - 1) // 2 for c in by_label.values())
        mixed = [g for g in lv["groups"] if len({labels.get(m) for m in g["members"]} - {None}) > 1]
        res[level] = dict(
            groups=len(lv["groups"]),
            grouped_items=len(group_of),
            singletons=len(lv["singletons"]),
            largest=max((len(g["members"]) for g in lv["groups"]), default=0),
            pair_precision=round(tp / max(tp + fp, 1), 3),
            pair_recall=round(tp / max(pos, 1), 3),
            tp=tp,
            fp=fp,
            positives=pos,
            groups_mixing_labels=len(mixed),
            items_in_mixed_groups=sum(len(g["members"]) for g in mixed),
        )
    return res


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("dirs", nargs="+")
    p.add_argument("--out", required=True)
    p.add_argument("--data")
    p.add_argument("--background")
    p.add_argument("--config", default=os.path.join(ROOT, "config", "relations.toml"))
    p.add_argument("--drop", default="")
    p.add_argument("--exempt-cap", default="", help="feature types never treated as common (proposal)")
    p.add_argument("--select")
    p.add_argument("--where", action="append", default=[], help="extra.<key>=<value> filter")
    p.add_argument("--split-mod", type=int)
    p.add_argument("--split-keep", default="")
    p.add_argument("--label-key", action="append", default=[], help="extra.<key> to score purity against")
    p.add_argument("--check", action="store_true", help="also run the full O(n^2) build_graph and compare groups")
    a = p.parse_args()
    t0 = time.time()
    if a.background:
        from eval.background import install

        install(a.background)
    exempt = {t for t in a.exempt_cap.split(",") if t}
    if exempt:
        # proposal: a one-to-one identifier is not generic because it is frequent;
        # never "common", and full strength whatever its document frequency
        original, original_rarity = Corpus.is_common, Corpus.rarity
        Corpus.is_common = lambda self, t, v: False if t in exempt else original(self, t, v)
        Corpus.rarity = lambda self, t, v: (
            (1.0 if self.df[t][v] > 0 else 0.0) if t in exempt else original_rarity(self, t, v)
        )
    cfg = Config.load(a.config)
    items, extras = load(
        a.dirs,
        a.data,
        {t for t in a.drop.split(",") if t},
        a.select,
        a.split_mod,
        {int(x) for x in a.split_keep.split(",") if x},
        dict(w.split("=", 1) for w in a.where),
    )
    enrich_generic(items, a.data)
    merge_visual_hashes(items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12))
    corpus = Corpus(items, cfg)
    print(f"{corpus.n} items, common limit {corpus.common_limit}, load {time.time() - t0:.0f}s", file=sys.stderr)
    pairs = candidate_pairs(corpus)
    levels = build_levels(corpus, pairs)
    print(f"built in {time.time() - t0:.0f}s", file=sys.stderr)
    if a.check:
        for level in LEVELS:
            full = graph.build_graph(corpus, level)
            mine = sorted(sorted(g["members"]) for g in levels[level]["groups"])
            theirs = sorted(sorted(g) for g in full.groups if len(g) > 1)
            print(f"check {level}: {'identical' if mine == theirs else 'DIFFERENT'} groups", file=sys.stderr)
    report = dict(
        n_items=corpus.n,
        common_limit=corpus.common_limit,
        candidate_pairs=len(pairs),
        background=a.background,
        dropped=a.drop,
        levels=levels,
        purity={},
    )
    for key in a.label_key:
        if key.startswith("f:"):
            labels = {i: min(it.features.get(key[2:], {None}) - {None}, default=None) for i, it in corpus.items.items()}
        else:
            labels = {i: extras.get(i, {}).get(key) for i in corpus.items}
        report["purity"][key] = purity(levels, labels)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    for key, res in report["purity"].items():
        for level, r in res.items():
            print(f"[{key}] {level}: {r}")
    for level in LEVELS:
        lv = levels[level]
        print(
            f"{level}: {len(lv['groups'])} groups, {len(lv['singletons'])} singletons, {lv['n_linked_edges']} links, "
            f"families {lv['linking_families']}"
        )


if __name__ == "__main__":
    main()
