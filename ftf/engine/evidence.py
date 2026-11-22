"""Pair evidence: per-family hits between two items and the edge they make at one link level."""

from __future__ import annotations

from dataclasses import dataclass, field

from ftf.engine.config import LEVEL_RANK, Config
from ftf.engine.corpus import Corpus
from ftf.engine.items import Item


@dataclass
class Hit:
    family: str
    tier: str
    corroboration_only: bool
    strength: float
    contribution: float
    values: list[str]
    common_ignored: list[str]
    detail: str = ""
    conflict: float = 0.0  # disagreement weight (evidence against a link)
    veto: bool = False  # disagreement on a one-to-one identifier: no link at affected levels
    conflict_values: list[str] = field(default_factory=list)


def stand_in_values(fam, a: Item, b: Item) -> list[tuple[str, str, str]]:
    """(A, B, value) for a family's stand_in pairs: on an item without type B, its type A value equal to
    type B on the other item. Values the two items already share within A or within B are left out
    (their own families score those)."""
    out = []
    for ta, tb in fam.stand_in:
        same = (a.features.get(ta, set()) & b.features.get(ta, set())) | (
            a.features.get(tb, set()) & b.features.get(tb, set())
        )
        for x, y in ((a, b), (b, a)):
            if x.features.get(tb):
                continue  # x knows its own B: A is only a claim next to it
            out += [(ta, tb, v) for v in sorted((x.features.get(ta, set()) & y.features.get(tb, set())) - same)]
    return out


def _within_window(a: Item, b: Item, days: int) -> bool:
    if a.observed is None or b.observed is None:
        return True  # missing data: do not penalise
    return abs((a.observed - b.observed).days) <= days


def pair_hits(a: Item, b: Item, corpus: Corpus) -> list[Hit]:
    cfg = corpus.cfg
    hits = []
    for fam in cfg.families.values():
        if fam.infrastructure and not _within_window(a, b, cfg.scoring["liveness_window_days"]):
            continue
        if fam.kind == "similarity":
            if fam.source is None:
                continue
            s = corpus.sim.get(fam.source, a.id, b.id)
            if s is None or s < fam.floor:
                continue
            if s >= fam.ceiling and fam.ceiling < 1.0:
                continue  # a stronger family covers this range
            span = (min(s, fam.ceiling) - fam.floor) / max(
                1e-9, (1.0 if fam.ceiling >= 1.0 else fam.ceiling) - fam.floor
            )
            strength = max(0.05, min(1.0, span))
            hits.append(
                Hit(
                    fam.name,
                    fam.tier,
                    fam.corroboration_only,
                    round(strength, 3),
                    round(fam.weight * strength, 3),
                    [],
                    [],
                    f"{fam.source} similarity {s:.2f}",
                )
            )
            continue
        conflict, conflict_vals = 0.0, []
        for t in fam.conflict_features:
            va, vb = a.features.get(t, set()), b.features.get(t, set())
            if va and vb and not (va & vb):
                conflict = fam.conflict_weight
                conflict_vals.append(f"{t}: {sorted(va)[0][:40]} vs {sorted(vb)[0][:40]}")
        best, shared_vals, common = 0.0, [], []
        for t in fam.features:
            va, vb = a.features.get(t, set()), b.features.get(t, set())
            shared = va & vb
            if not shared:
                continue
            common += [f"{t}={v}" for v in sorted(shared) if corpus.is_common(t, v)]
            scored = sorted(((corpus.rarity(t, v), v) for v in shared if not corpus.is_common(t, v)), reverse=True)
            if not scored:
                continue
            if fam.kind == "id":
                s = scored[0][0]
            else:
                union = {v for v in va | vb if not corpus.is_common(t, v)}
                num = sum(r for r, _ in scored)
                den = sum(corpus.rarity(t, v) for v in union) or 1.0
                s = min(1.0, 2.0 * num / den) * min(1.0, len(scored) / fam.min_shared)
            if s > 0:
                shared_vals += [f"{t}={v}" for _, v in scored[:3]]
            best = max(best, s)
        for ta, tb, v in stand_in_values(fam, a, b):
            if corpus.is_common(ta, v) or corpus.is_common(tb, v):
                common.append(f"{ta}~{tb}={v}")
                continue
            s = min(corpus.rarity(ta, v), corpus.rarity(tb, v))
            if s > 0:
                shared_vals.append(f"{ta}~{tb}={v}")
            best = max(best, s)
        if best > 0 or common or conflict:
            hits.append(
                Hit(
                    fam.name,
                    fam.tier,
                    fam.corroboration_only,
                    round(best, 3),
                    round(fam.weight * best, 3),
                    shared_vals[:6],
                    common[:4],
                    conflict=conflict,
                    conflict_values=conflict_vals,
                    veto=bool(conflict and fam.conflict_veto),
                )
            )
    hits.sort(key=lambda h: -h.contribution)
    return hits


@dataclass
class Edge:
    a: str
    b: str
    level: str
    weight: float
    primary: float
    corroboration: float
    bonus: float
    conflict: float
    families: list[str]
    hits: list[Hit]
    cut: bool = False  # removed when grouping (see cut_reason)
    cut_reason: str = ""  # "bridge": the chaining guard; "community": the Louvain split

    @property
    def linked(self) -> bool:
        return self.weight > 0 and not self.cut


def needs_backing(a: Item, b: Item, level: str, cfg: Config, hits: list[Hit]) -> bool:
    """True when a `requires` rule applies to this pair at this level and none of its families contributes."""
    r = cfg.requires.get(level)
    if not r or not r["any_of"]:
        return False
    if r["when_both"] and not all(any(t in it.features for t in r["when_both"]) for it in (a, b)):
        return False
    return not any(h.family in r["any_of"] and h.contribution > 0 for h in hits)


def edge_at(a: Item, b: Item, level: str, corpus: Corpus, hits: list[Hit] | None = None) -> Edge:
    cfg = corpus.cfg
    hits = pair_hits(a, b, corpus) if hits is None else hits
    rank = LEVEL_RANK[level]
    scale = {h.family: cfg.families[h.family].scale_at(level) for h in hits if h.family in cfg.families}
    primary = sum(
        h.contribution * scale.get(h.family, 1.0)
        for h in hits
        if not h.corroboration_only and LEVEL_RANK[h.tier] <= rank
    )
    corr_raw = sum(
        h.contribution * scale.get(h.family, 1.0) for h in hits if h.corroboration_only or LEVEL_RANK[h.tier] > rank
    )
    # disagreement on identity values: counts from campaign level up to the family's tier
    against = [h for h in hits if h.conflict and level != "page" and rank <= LEVEL_RANK[h.tier]]
    conflict = sum(h.conflict for h in against)
    vetoed = any(h.veto for h in against)
    fams = [h.family for h in hits if h.contribution > 0]
    primary_fams = [
        h.family
        for h in hits
        if h.contribution * scale.get(h.family, 1.0) >= 0.2 and not h.corroboration_only and LEVEL_RANK[h.tier] <= rank
    ]
    if primary <= 0:
        return Edge(a.id, b.id, level, 0.0, 0.0, round(corr_raw, 3), 0.0, round(conflict, 3), fams, hits)
    corr = min(corr_raw, cfg.scoring["corroboration_cap"] * primary)
    bonus = cfg.scoring["diversity_bonus"] * min(max(len(primary_fams) - 1, 0), cfg.scoring["diversity_cap"])
    weight = primary + corr + bonus - conflict
    unbacked = needs_backing(a, b, level, cfg, hits)
    if vetoed or unbacked or weight < cfg.thresholds[level]:
        weight = 0.0
    return Edge(
        a.id,
        b.id,
        level,
        round(max(weight, 0.0), 3),
        round(primary, 3),
        round(corr, 3),
        round(bonus, 3),
        round(conflict, 3),
        fams,
        hits,
    )
