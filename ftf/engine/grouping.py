"""Grouping: connected components of linked edges, the chaining guard, candidate blocking and group shape."""

from __future__ import annotations

import collections
import itertools
from dataclasses import dataclass, field

from ftf.engine.config import LEVEL_RANK
from ftf.engine.corpus import Corpus
from ftf.engine.evidence import Edge, edge_at, pair_hits


def components(ids: list[str], edges: list[Edge]) -> list[list[str]]:
    parent = {i: i for i in ids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in edges:
        if e.linked:
            parent[find(e.a)] = find(e.b)
    groups = collections.defaultdict(list)
    for i in ids:
        groups[find(i)].append(i)
    return sorted((sorted(g) for g in groups.values()), key=lambda g: (-len(g), g))


def edges_inside_groups(groups: dict[str, list[str]], edges: list[Edge]) -> dict[str, list[Edge]]:
    """Linked edges whose both ends sit in the same group, indexed by group id (one pass over the edges).

    score_group and group_shape filter `edges` to the group themselves; handing them this
    group's own edges gives the same result without scanning every edge once per group.
    """
    group_of = {m: gid for gid, ms in groups.items() for m in ms}
    inside: dict[str, list[Edge]] = {gid: [] for gid in groups}
    for e in edges:
        ga = group_of.get(e.a)
        if e.linked and ga is not None and ga == group_of.get(e.b):
            inside[ga].append(e)
    return inside


def spanning_edges(members: list[str], edges: list[Edge]) -> list[Edge]:
    """The strongest edges that keep a group connected (maximum spanning forest, Kruskal).

    A campaign of n materials often has close to n*(n-1)/2 linked pairs; n-1 of them already
    show why the group holds together.
    """
    parent = {m: m for m in members}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    out = []
    for e in sorted(edges, key=lambda e: -e.weight):  # stable: equal weights keep the edge order
        if e.a in parent and e.b in parent:
            ra, rb = find(e.a), find(e.b)
            if ra != rb:
                parent[ra] = rb
                out.append(e)
    return out


def score_group(members: list[str], edges: list[Edge]) -> tuple[float, list[str]]:
    """Ledgerhound-style group confidence: linked edge weight per member.

    Returns the score and the relation families that create the links at this level.
    """
    ms = set(members)
    inside = [e for e in edges if e.linked and e.a in ms and e.b in ms]
    if len(ms) < 2 or not inside:
        return 0.0, []
    rank = LEVEL_RANK[inside[0].level]
    fams = sorted(
        {
            h.family
            for e in inside
            for h in e.hits
            if h.contribution > 0 and not h.corroboration_only and LEVEL_RANK[h.tier] <= rank
        }
    )
    score = sum(e.weight for e in inside) / len(ms)
    return round(score, 3), fams


def group_shape(members: list[str], edges: list[Edge], corpus: Corpus) -> dict:
    """Representative and weakest link of a group.

    representative: the member most strongly linked to the rest (sum of linked edge weights),
    ties broken by how much the material carries (features, text), so a thin, empty item
    never stands for the group. weakest_link: the lowest linked edge weight inside the group.
    """
    ms = set(members)
    inside = [e for e in edges if e.linked and e.a in ms and e.b in ms]
    if len(ms) < 2 or not inside:
        return {"representative": members[0] if members else None, "weakest_link": None}
    strength: collections.defaultdict[str, float] = collections.defaultdict(float)
    for e in inside:
        strength[e.a] += e.weight
        strength[e.b] += e.weight

    def richness(m: str) -> tuple:
        it = corpus.items[m]
        return (round(strength[m], 3), sum(len(v) for v in it.features.values()), len(it.text or ""), m)

    return {"representative": max(ms, key=richness), "weakest_link": round(min(e.weight for e in inside), 3)}


def confidence_label(score: float) -> str:
    return "high" if score >= 2.0 else "medium" if score >= 1.0 else "low" if score > 0 else "-"


def _bridges(ids: list[str], edges: list[Edge]) -> list[Edge]:
    """Edges whose removal disconnects their component (iterative Tarjan)."""
    adj = collections.defaultdict(list)
    for n, e in enumerate(edges):
        if e.linked:
            adj[e.a].append((e.b, n))
            adj[e.b].append((e.a, n))
    disc, low, out, clock = {}, {}, [], 0
    for root in ids:
        if root in disc:
            continue
        disc[root] = low[root] = clock
        clock += 1
        stack = [(root, -1, iter(adj[root]))]
        while stack:
            node, via, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                stack.pop()
                if stack:
                    parent = stack[-1][0]
                    low[parent] = min(low[parent], low[node])
                    if low[node] > disc[parent]:
                        out.append(edges[via])
                continue
            other, n = nxt
            if n == via:
                continue
            if other in disc:
                low[node] = min(low[node], disc[other])
            else:
                disc[other] = low[other] = clock
                clock += 1
                stack.append((other, n, iter(adj[other])))
    return out


def _side_size(start: str, edges: list[Edge], skip: Edge) -> int:
    adj = collections.defaultdict(list)
    for e in edges:
        if e.linked and e is not skip:
            adj[e.a].append(e.b)
            adj[e.b].append(e.a)
    seen, todo = {start}, [start]
    while todo:
        for nb in adj[todo.pop()]:
            if nb not in seen:
                seen.add(nb)
                todo.append(nb)
    return len(seen)


def apply_chaining_guard(ids: list[str], edges: list[Edge], min_weight: float) -> list[Edge]:
    """Cut weak bridges that join two groups of two or more items each.

    Connected components chain: one weak link between two real campaigns merges
    them. A single bridge that is the only thing holding two multi-item groups
    together must be strong on its own, otherwise it is cut and reported.
    """
    cut = []
    while True:
        weak = [
            e
            for e in _bridges(ids, edges)
            if e.weight < min_weight and _side_size(e.a, edges, e) >= 2 and _side_size(e.b, edges, e) >= 2
        ]
        if not weak:
            return cut
        worst = min(weak, key=lambda e: e.weight)
        worst.cut = True
        cut.append(worst)


@dataclass
class Graph:
    level: str
    corpus: Corpus
    edges: list[Edge]
    groups: list[list[str]]
    cut_edges: list[Edge] = field(default_factory=list)

    def group_of(self, item_id: str) -> list[str]:
        return next(g for g in self.groups if item_id in g)


TEXT_TERMS_PER_ITEM = 12
"""Highest-weighted TF-IDF terms per material used to find near-identical texts."""


def candidate_pairs(corpus: Corpus, ids: list[str]) -> list[tuple[str, str]]:
    """Pairs that could be linked at some level, found by blocking instead of comparing all pairs.

    A pair can only be linked if a family that is allowed to create links fires, so
    candidates come from three lanes:
      1. sharing a non-common value of a feature type in such a family (identifiers,
         domains, hosts, files, images, titles, kit traces ...);
      2. sharing one of the most characteristic text terms (near-identical text);
      3. both having an HTML fingerprint (TLSH), which few materials do.
    Corroboration-only families cannot link on their own and create no candidates.
    """
    cfg = corpus.cfg
    linking_types = {t for t, f in cfg.type_to_family.items() if not cfg.families[f].corroboration_only}
    linking_types.add("visual_phash")
    wanted = set(ids)
    buckets: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for iid in ids:
        it = corpus.items[iid]
        for t in linking_types & set(it.features):
            for v in it.features[t]:
                if not corpus.is_common(t, v):
                    buckets[(t, v)].append(iid)
        terms = sorted(corpus.sim.vec.get(iid, {}).items(), key=lambda kv: -kv[1])[:TEXT_TERMS_PER_ITEM]
        for term, _ in terms:
            buckets[("_text", term)].append(iid)
    pairs: set[tuple[str, str]] = set()
    for members in buckets.values():
        if len(members) > 1:
            pairs.update(itertools.combinations(sorted(members), 2))
    with_html = sorted(i for i in ids if corpus.items[i].html_tlsh)
    pairs.update(itertools.combinations(with_html, 2))
    return sorted(p for p in pairs if p[0] in wanted and p[1] in wanted)


def build_graph(corpus: Corpus, level: str, ids: list[str] | None = None, hit_cache: dict | None = None) -> Graph:
    ids = list(corpus.items) if ids is None else ids
    edges = []
    for x, y in candidate_pairs(corpus, ids):
        a, b = corpus.items[x], corpus.items[y]
        hits = None
        if hit_cache is not None:
            key = (x, y) if x < y else (y, x)
            if key not in hit_cache:
                hit_cache[key] = pair_hits(a, b, corpus)
            hits = hit_cache[key]
        e = edge_at(a, b, level, corpus, hits)
        if e.linked or e.hits:
            edges.append(e)
    cut = apply_chaining_guard(ids, edges, corpus.cfg.guard.get("bridge_min_weight", 0.0))
    return Graph(level, corpus, edges, components(ids, edges), cut)
