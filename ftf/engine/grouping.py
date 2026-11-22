"""Grouping: from scored pair edges to campaign groups. Overview with the explanation of each step: docs/CLUSTERING.md.

Steps, in the order build_graph runs them:
  1. candidate_pairs        blocking: only pairs sharing a rare value, a top text term or an HTML hash
  2. edge_at (evidence.py)  edge weight from rarity-weighted evidence; vetoes and [requires] rules zero it
  3. components             connected components of edges with weight > 0 (union-find)
  4a. apply_chaining_guard  cut weak bridges between two parts of >= 2 items (Tarjan)   -> cut_reason "bridge"
  4b. split_communities     weighted Louvain at low resolution cuts loosely joined parts -> cut_reason "community"
  5. score_group, group_shape, spanning_edges   confidence, representative, weakest link, backbone

Every cut edge keeps its weight and cut_reason, so ftf/explain.py can say why two items are apart.
"""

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


def _bridges(ids: list[str], edges: list[Edge]) -> list[tuple[Edge, int, int]]:
    """Linked edges whose removal disconnects their component (iterative Tarjan), each with the number
    of items left on the side of `edge.a` and of `edge.b` once it is removed (subtree size from the DFS)."""
    adj = collections.defaultdict(list)
    for n, e in enumerate(edges):
        if e.linked:
            adj[e.a].append((e.b, n))
            adj[e.b].append((e.a, n))
    disc: dict[str, int] = {}
    low: dict[str, int] = {}
    size: dict[str, int] = {}
    out: list[tuple[Edge, int, int]] = []
    clock = 0
    for root in ids:
        if root in disc:
            continue
        disc[root] = low[root] = clock
        size[root] = 1
        clock += 1
        found: list[tuple[int, str]] = []  # (edge index, child node) of the bridges in this component
        stack = [(root, -1, iter(adj[root]))]
        while stack:
            node, via, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                stack.pop()
                if stack:
                    parent = stack[-1][0]
                    low[parent] = min(low[parent], low[node])
                    size[parent] += size[node]
                    if low[node] > disc[parent]:
                        found.append((via, node))
                continue
            other, n = nxt
            if n == via:
                continue
            if other in disc:
                low[node] = min(low[node], disc[other])
            else:
                disc[other] = low[other] = clock
                size[other] = 1
                clock += 1
                stack.append((other, n, iter(adj[other])))
        total = size[root]
        for n, child in found:
            e = edges[n]
            child_side, other_side = size[child], total - size[child]
            out.append((e, child_side, other_side) if e.a == child else (e, other_side, child_side))
    return out


def apply_chaining_guard(ids: list[str], edges: list[Edge], min_weight: float) -> list[Edge]:
    """Cut weak bridges that join two groups of two or more items each.

    Connected components chain: one weak link between two real campaigns merges
    them. A single bridge that is the only thing holding two multi-item groups
    together must be strong on its own, otherwise it is cut and reported.
    The weakest such bridge is cut first, then bridges and side sizes are recomputed.
    """
    cut = []
    linked = [e for e in edges if e.linked]
    while True:
        weak = [
            e for e, side_a, side_b in _bridges(ids, linked) if e.weight < min_weight and side_a >= 2 and side_b >= 2
        ]
        if not weak:
            return cut
        worst = min(weak, key=lambda e: e.weight)
        worst.cut = True
        worst.cut_reason = "bridge"
        cut.append(worst)
        linked = [e for e in linked if e is not worst]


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
      3. both having an HTML fingerprint (TLSH), which few materials do;
      4. a family's `stand_in` pairs: type A on an item without type B equal to type B on
         another (a domain under an ad on a screenshot and a page's own domain).
    Corroboration-only families cannot link on their own and create no candidates.
    """
    cfg = corpus.cfg
    linking_types = {t for t, f in cfg.type_to_family.items() if not cfg.families[f].corroboration_only}
    linking_types.add("visual_phash")
    stand_in = [p for f in cfg.families.values() if not f.corroboration_only for p in f.stand_in]
    wanted = set(ids)
    buckets: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for iid in ids:
        it = corpus.items[iid]
        for t in linking_types & set(it.features):
            for v in it.features[t]:
                if not corpus.is_common(t, v):
                    buckets[(t, v)].append(iid)
        for ta, tb in stand_in:
            own = it.features.get(tb, set())
            for v in own or it.features.get(ta, set()):  # A only on items lacking B
                if not (corpus.is_common(ta, v) or corpus.is_common(tb, v)):
                    buckets[(f"_stand_in:{ta}~{tb}", v)].append(iid)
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
    cut = cut_edges(ids, edges, corpus.cfg.guard)
    return Graph(level, corpus, edges, components(ids, edges), cut)


def cut_edges(ids: list[str], edges: list[Edge], guard: dict) -> list[Edge]:
    """Apply the [guard] rules to the linked edges (marks them cut) and return the cut edges.

    bridge_min_weight: the chaining guard (weak bridges between two groups).
    community = "louvain" (on in config/relations.toml): also split groups into modularity communities.
    """
    cut = apply_chaining_guard(ids, edges, guard.get("bridge_min_weight", 0.0))
    if guard.get("community") == "louvain":
        cut += split_communities(ids, edges, float(guard.get("resolution", 1.0)))
    return cut


def split_communities(ids: list[str], edges: list[Edge], resolution: float) -> list[Edge]:
    """Split each connected group into weighted modularity communities (Louvain) and cut the edges between them.

    Runs after the bridge guard: a group held together by a few weak links between two dense parts
    comes apart even when no single link is a bridge. Deterministic (fixed node order).

    Measured (gold dev to choose, validation once; test untouched). Campaign F1 on dev: guard only 0.94;
    with Louvain at resolution 0.5 0.88, 1.0 0.62, 2.0 0.12: modularity splits large campaigns of uneven
    size and chains of rotated domains. At 0.1 (and 0.2) it only cuts loose weak bridges: dev 1 campaign
    and 2 operator false links fewer, recall unchanged; validation 1 operator false link fewer; sample,
    external 113, stress and the duplicate check identical. Splitting cannot join missed pairs (48/61).
    """
    cut = []
    groups = {str(k): g for k, g in enumerate(components(ids, edges)) if len(g) >= 3}
    inside_of = edges_inside_groups(groups, edges)
    for key, group in groups.items():
        inside = inside_of[key]
        parts = louvain(group, [(e.a, e.b, e.weight) for e in inside], resolution)
        if len(parts) < 2:
            continue
        part_of = {m: k for k, ms in enumerate(parts) for m in ms}
        for e in inside:
            if part_of[e.a] != part_of[e.b]:
                e.cut = True
                e.cut_reason = "community"
                cut.append(e)
    return cut


def louvain(nodes: list[str], wedges: list[tuple[str, str, float]], resolution: float = 1.0) -> list[set[str]]:
    """Weighted Louvain modularity communities (local moving + aggregation), deterministic node order."""
    # adjacency of the current level: node -> {neighbour: weight}
    adj: dict[str, dict[str, float]] = {n: {} for n in nodes}
    for a, b, w in wedges:
        adj[a][b] = adj[a].get(b, 0.0) + w
        adj[b][a] = adj[b].get(a, 0.0) + w
    members: dict[str, set[str]] = {n: {n} for n in nodes}  # level node -> original nodes
    while True:
        m2 = sum(sum(nb.values()) for nb in adj.values())  # 2m
        if m2 <= 0:
            break
        degree = {n: sum(nb.values()) for n, nb in adj.items()}
        comm = {n: n for n in adj}
        tot = dict(degree)  # community -> sum of degrees
        moved_any = False
        improved = True
        while improved:
            improved = False
            for n in sorted(adj):
                c_old = comm[n]
                k = degree[n]
                links: dict[str, float] = {}
                for nb, w in adj[n].items():
                    if nb != n:
                        links[comm[nb]] = links.get(comm[nb], 0.0) + w
                tot[c_old] -= k
                best, best_gain = c_old, links.get(c_old, 0.0) - resolution * tot[c_old] * k / m2
                for c in sorted(links):
                    gain = links[c] - resolution * tot[c] * k / m2
                    if gain > best_gain + 1e-12:
                        best, best_gain = c, gain
                tot[best] += k
                if best != c_old:
                    comm[n] = best
                    improved = moved_any = True
        if not moved_any:
            break
        # aggregate communities into nodes of the next level
        new_adj: dict[str, dict[str, float]] = {}
        new_members: dict[str, set[str]] = {}
        for n, c in comm.items():
            new_members.setdefault(c, set()).update(members[n])
            row = new_adj.setdefault(c, {})
            for nb, w in adj[n].items():
                row[comm[nb]] = row.get(comm[nb], 0.0) + w
        adj, members = new_adj, new_members
    return sorted(members.values(), key=lambda s: (-len(s), sorted(s)))
