"""Candidate pool: pairs of materials worth labelling, with their strata.

  .venv/bin/python -I eval/gold/pool.py [--random 3000]

Materials: live Meta Ad Library ads (data/eval/meta_pl/features + data/discover/features, deduplicated by
ad id), the external capture set (scratch merged_feats, minus the organizer ids) and the 13 organizer
materials (out/features; raw files under ../do_udostępnienia are only read).

Candidates (a pair is kept if any applies):
  shared         any shared, non-common feature value of any family (corroboration-only included), or text /
                 HTML similarity above the lowest family floor (blocking: eval/datasets_eval.candidate_pairs,
                 so no naive all-pairs over thousands of items);
  near_threshold campaign weight before the threshold between 0.3 and 1.2 (default config);
  baseline_only  a simple baseline of eval/benchmark.py links it (same domain / page / title, near-duplicate
                 image, text cosine >= 0.6, DOM or TLSH similarity) but the engine does not;
  engine_linked  the engine links it at campaign level (edge or same group, default config);
  random         random pairs with no shared evidence, as background negatives.

Writes data/gold/pool.jsonl (PoolPair rows) and data/gold/pool_summary.json.
"""

from __future__ import annotations

import argparse
import collections
import copy
import itertools
import json
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
from strata import PairFacts, primary_stratum, strata_of  # noqa: E402

from ftf.graph import (  # noqa: E402
    Config,
    Corpus,
    apply_chaining_guard,
    components,
    edge_at,
    enrich_generic,
    enrich_with_rdap,
    load_items,
    merge_visual_hashes,
    pair_hits,
)
from gold import GOLD_DIR, POOL_PATH, PoolPair, pair_id, write_json, write_jsonl  # noqa: E402

SCRATCH = "/private/tmp/claude-501/-Users-lukasz-Code-HackNation/2b43a78d-ba9e-4f93-a0f8-bc1fdb702159/scratchpad"
META_DIRS = [os.path.join(ROOT, "data/eval/meta_pl/features"), os.path.join(ROOT, "data/discover/features")]
EXT_DIR = os.path.join(SCRATCH, "merged_feats")
ORG_DIR = os.path.join(ROOT, "out/features")
ORG_DATA = os.path.join(os.path.dirname(ROOT), "do_udostępnienia")
RDAP = os.path.join(SCRATCH, "infra/rdap_summary.json")
CONFIGS = {
    "default": os.path.join(ROOT, "config/relations.toml"),
    "full": os.path.join(ROOT, "config/relations_full.toml"),
}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- materials


class Materials:
    """All items (enriched, visual hashes not merged), their source and the path of their raw record."""

    def __init__(self):
        self.items, self.source, self.path = [], {}, {}
        org_ids = set()
        org = load_items(ORG_DIR)
        enrich_with_rdap(org, RDAP)
        enrich_generic(org, ORG_DATA if os.path.isdir(ORG_DATA) else None)
        for it in org:
            org_ids.add(it.id)
            self._add(it, "organizer", ORG_DIR)
        ext = [it for it in load_items(EXT_DIR) if it.id not in org_ids]
        enrich_with_rdap(ext, RDAP)
        enrich_generic(ext, None)
        for it in ext:
            self._add(it, "external", EXT_DIR)
        seen = set()
        for d in META_DIRS:
            meta = [it for it in load_items(d) if it.id not in seen]
            enrich_generic(meta, None)
            for it in meta:
                seen.add(it.id)
                self._add(it, "meta_ad", d)
        self.byid = {it.id: it for it in self.items}

    def _add(self, it, source, d):
        self.items.append(it)
        self.source[it.id] = source
        self.path[it.id] = os.path.join(d, it.id.replace("/", "__") + ".json")

    def record(self, item_id: str) -> dict:
        with open(self.path[item_id], encoding="utf-8") as fh:
            return json.load(fh)

    def counts(self) -> dict:
        return dict(collections.Counter(self.source.values()))


# ---------------------------------------------------------------- engine


class EngineRun:
    """One config over all materials: corpus, pair hits on candidate pairs, edges and groups per level."""

    def __init__(self, mats: Materials, key: str, pairs: set | None = None):
        t = time.time()
        self.key = key
        cfg = Config.load(CONFIGS[key])
        items = copy.deepcopy(mats.items)
        merge_visual_hashes(items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12))
        self.corpus = Corpus(items, cfg)
        if pairs is None:
            from eval.datasets_eval import candidate_pairs

            pairs = candidate_pairs(self.corpus)
        self.hits = {}
        for a, b in pairs:
            h = pair_hits(self.corpus.items[a], self.corpus.items[b], self.corpus)
            if h:
                self.hits[(a, b)] = h
        self._levels = {}
        log(f"engine[{key}]: {len(self.hits)} pairs with hits, {time.time() - t:.0f}s")

    def hits_of(self, a: str, b: str):
        a, b = sorted((a, b))
        if (a, b) not in self.hits:
            self.hits[(a, b)] = pair_hits(self.corpus.items[a], self.corpus.items[b], self.corpus)
        return self.hits[(a, b)]

    def level(self, level: str) -> dict:
        """edges {(a,b): Edge} (all pairs with hits), group id per item, cut pairs."""
        if level not in self._levels:
            ids = sorted(self.corpus.items)
            edges = {
                p: edge_at(self.corpus.items[p[0]], self.corpus.items[p[1]], level, self.corpus, h)
                for p, h in self.hits.items()
            }
            cut = apply_chaining_guard(
                ids, [e for e in edges.values() if e.linked], self.corpus.cfg.guard.get("bridge_min_weight", 0.0)
            )
            groups = components(ids, [e for e in edges.values() if e.linked])
            gid = {m: n for n, g in enumerate(groups) for m in g}
            self._levels[level] = dict(edges=edges, gid=gid, cut={tuple(sorted((e.a, e.b))) for e in cut})
        return self._levels[level]

    def verdict(self, a: str, b: str, level: str) -> dict:
        a, b = sorted((a, b))
        lv = self.level(level)
        e = lv["edges"].get((a, b))
        raw = (e.primary + e.corroboration + e.bonus - e.conflict) if e is not None and e.primary > 0 else 0.0
        return dict(
            edge=bool(e is not None and e.linked),
            group=lv["gid"][a] == lv["gid"][b],
            raw=round(raw, 3),
            cut=(a, b) in lv["cut"],
        )


# ---------------------------------------------------------------- baselines (simple fixed rules, pool only)

POOL_BASELINE_RULES = (
    "same domain | same page id | same title | image pHash&dHash<=12 | text cosine>=0.6 | "
    "DOM shingle Jaccard>=0.6 | TLSH sim>=0.8"
)


def baseline_pairs(items) -> set:
    from eval.benchmark import Mods

    M = Mods(items)
    link = np.zeros((M.n, M.n), bool)
    for name in ("domain", "page", "title"):
        eq, av = M.get(name)
        link |= eq & av[:, None] & av[None, :]
    dist, av = M.get("visual")
    link |= (dist <= 12) & av[:, None] & av[None, :]
    s, av = M.get("text")
    link |= (s >= 0.6) & av[:, None] & av[None, :]
    s, av = M.get("dom")
    link |= (s >= 0.6) & av[:, None] & av[None, :]
    s, av = M.get("tlsh")
    link |= (s >= 0.8) & av[:, None] & av[None, :]
    iu = np.argwhere(np.triu(link, 1))
    return {tuple(sorted((M.ids[i], M.ids[j]))) for i, j in iu}


# ---------------------------------------------------------------- facts per pair


def _vals(it, *types):
    return {v for t in types for v in it.features.get(t, ())}


def pair_facts(
    a: str, b: str, mats: Materials, full: EngineRun, default: EngineRun, baseline: set, text_cos: dict, is_random: bool
) -> PairFacts:
    ia, ib = full.corpus.items[a], full.corpus.items[b]
    # families from both configs (the default config has feature types the full one lacks, and vice versa)
    hits = full.hits_of(a, b) + default.hits_of(a, b)
    pos = {h.family for h in hits if h.contribution > 0}
    prim = {h.family for h in hits if h.contribution > 0 and not h.corroboration_only}
    vetoed = any(h.veto for h in hits)
    dv = default.verdict(a, b, "campaign")
    vis_a = bool(_vals(ia, "visual_phash"))
    vis_b = bool(_vals(ib, "visual_phash"))
    return PairFacts(
        sources=(mats.source[a], mats.source[b]),
        families=pos,
        primary_families=prim,
        vetoed=vetoed,
        title_a=ia.title,
        title_b=ib.title,
        domains_a=_vals(ia, "page_reg_domain", "ad_display_domain"),
        domains_b=_vals(ib, "page_reg_domain", "ad_display_domain"),
        page_ids_a=_vals(ia, "ad_library_page_id"),
        page_ids_b=_vals(ib, "ad_library_page_id"),
        page_names_a=_vals(ia, "ad_library_page_name"),
        page_names_b=_vals(ib, "ad_library_page_name"),
        text_cosine=text_cos.get((a, b), 0.0),
        visual_a=vis_a,
        visual_b=vis_b,
        shared_visual=bool(_vals(ia, "visual_phash") & _vals(ib, "visual_phash")),
        bridge_cut=dv["cut"],
        engine_linked=dv["edge"] or dv["group"],
        campaign_raw=dv["raw"],
        baseline_linked=(a, b) in baseline,
        random=is_random,
    )


def text_cosines(corpus: Corpus, pairs) -> dict:
    sim = corpus.sim
    return {p: round(sim.text(*p) or 0.0, 3) for p in pairs}


# ---------------------------------------------------------------- build


def build(n_random: int, seed: int = 7) -> tuple[list[PoolPair], dict]:
    t0 = time.time()
    mats = Materials()
    log(f"materials: {mats.counts()} ({time.time() - t0:.0f}s)")
    full = EngineRun(mats, "full")
    default = EngineRun(mats, "default", pairs=set(full.hits))
    # the default config's own blocking can find pairs the full one does not (different feature types)
    from eval.datasets_eval import candidate_pairs

    for p in candidate_pairs(default.corpus) - set(default.hits):
        h = pair_hits(default.corpus.items[p[0]], default.corpus.items[p[1]], default.corpus)
        if h:
            default.hits[p] = h
    shared = {p for p, h in full.hits.items() if any(x.contribution > 0 for x in h)} | {
        p for p, h in default.hits.items() if any(x.contribution > 0 for x in h)
    }
    camp = default.level("campaign")
    linked = {p for p, e in camp["edges"].items() if e.linked}
    near = {
        p
        for p, e in camp["edges"].items()
        if e.primary > 0 and 0.3 <= e.primary + e.corroboration + e.bonus - e.conflict <= 1.2
    }
    baseline = baseline_pairs(list(full.corpus.items.values()))
    base_only = {p for p in baseline if p not in linked and camp["gid"][p[0]] != camp["gid"][p[1]]}
    # engine-linked also covers same-group pairs without a direct edge (transitive), capped per group
    by_group = collections.defaultdict(list)
    for i, g in camp["gid"].items():
        by_group[g].append(i)
    rng = random.Random(seed)
    group_pairs = set()
    for members in by_group.values():
        if len(members) < 2:
            continue
        allp = list(itertools.combinations(sorted(members), 2))
        group_pairs |= set(rng.sample(allp, min(len(allp), 200)))
    ids = sorted(mats.byid)
    rand = set()
    while len(rand) < n_random:
        a, b = sorted(rng.sample(ids, 2))
        if (a, b) not in shared and (a, b) not in baseline:
            rand.add((a, b))
    reasons = collections.defaultdict(list)
    for name, ps in (
        ("shared", shared),
        ("near_threshold", near),
        ("baseline_only", base_only),
        ("engine_linked", linked | group_pairs),
        ("random", rand),
    ):
        for p in ps:
            reasons[p].append(name)
    log(
        f"pool pairs: {len(reasons)} (shared {len(shared)}, near {len(near)}, baseline-only {len(base_only)}, "
        f"engine-linked {len(linked | group_pairs)}, random {len(rand)}) {time.time() - t0:.0f}s"
    )
    cos = text_cosines(full.corpus, reasons)
    rows = []
    for (a, b), why in reasons.items():
        f = pair_facts(a, b, mats, full, default, baseline, cos, "random" in why)
        st = [s.value for s in strata_of(f)]
        if not st:
            continue
        rows.append(
            PoolPair(
                pair_id=pair_id(a, b),
                a=a,
                b=b,
                sources=f.sources,
                reasons=sorted(why),
                strata=st,
                families=sorted(f.families),
                campaign_raw=f.campaign_raw,
            )
        )
    rows.sort(key=lambda r: r.pair_id)
    summary = dict(
        materials=mats.counts(),
        pairs=len(rows),
        seconds=round(time.time() - t0),
        baseline_rules=POOL_BASELINE_RULES,
        by_reason=dict(collections.Counter(r for x in rows for r in x.reasons)),
        by_stratum_any=dict(collections.Counter(s for x in rows for s in x.strata).most_common()),
        by_stratum_primary=dict(collections.Counter(primary_stratum(x.strata) for x in rows).most_common()),
        by_source_pair=dict(collections.Counter("|".join(sorted(x.sources)) for x in rows).most_common()),
    )
    return rows, summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--random", type=int, default=3000, help="random background pairs")
    args = ap.parse_args()
    rows, summary = build(args.random)
    write_jsonl(POOL_PATH, rows)
    write_json(os.path.join(GOLD_DIR, "pool_summary.json"), summary)
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
