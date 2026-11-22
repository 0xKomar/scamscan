"""Assigning a new item to the known groups of a graph: attach, ambiguous or new."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

from ftf.engine.evidence import Hit, edge_at
from ftf.engine.grouping import Graph


class GroupCandidate(TypedDict):
    """One known group scored against a new item (best edge to any member)."""

    group: list[str]
    score: float
    linked_members: int
    evidence: list[Hit]


@dataclass
class Assignment:
    item: str
    level: str
    decision: str  # "attach", "ambiguous" or "new"
    group: list[str] | None
    score: float
    runner_up: float
    candidates: list[GroupCandidate]


def assign(item_id: str, graph: Graph, hit_cache: dict | None = None) -> Assignment:
    """Score one item against the groups of `graph` (which must not contain it)."""
    corpus, level = graph.corpus, graph.level
    new = corpus.items[item_id]
    per_group: list[GroupCandidate] = []
    for g in graph.groups:
        if not g:
            continue
        edges = [
            edge_at(
                new,
                corpus.items[m],
                level,
                corpus,
                hit_cache.get((item_id, m) if item_id < m else (m, item_id)) if hit_cache is not None else None,
            )
            for m in g
        ]
        best = max(edges, key=lambda e: e.weight)  # first of equal weights, as before
        per_group.append(
            GroupCandidate(
                group=g,
                score=best.weight,
                linked_members=sum(1 for e in edges if e.linked),
                evidence=[h for h in best.hits if h.contribution > 0][:5],
            )
        )
    per_group.sort(key=lambda r: -r["score"])
    top = per_group[0] if per_group else None
    second = per_group[1]["score"] if len(per_group) > 1 else 0.0
    if not top or top["score"] <= 0:
        return Assignment(item_id, level, "new", None, 0.0, second, per_group[:3])
    margin = corpus.cfg.thresholds["ambiguity_margin"]
    decision = "ambiguous" if second > 0 and top["score"] - second < margin else "attach"
    return Assignment(item_id, level, decision, top["group"], top["score"], second, per_group[:3])
