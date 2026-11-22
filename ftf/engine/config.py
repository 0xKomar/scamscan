"""Engine configuration: link levels, relation families and scoring settings (config/relations.toml)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field

LEVELS = ("page", "campaign", "operator", "tooling")
LEVEL_RANK = {lvl: n for n, lvl in enumerate(LEVELS)}
VISUAL_TYPES = ("image_phash", "screenshot_phash", "video_frame_phash")


@dataclass(frozen=True)
class Family:
    name: str
    tier: str
    weight: float
    kind: str
    features: tuple[str, ...] = ()
    source: str | None = None
    floor: float = 0.0
    ceiling: float = 1.0
    corroboration_only: bool = False
    infrastructure: bool = False
    conflict_features: tuple[str, ...] = ()
    conflict_weight: float = 0.0
    conflict_veto: bool = False
    min_shared: int = 1  # set kind: shared values needed for full strength
    exempt_from_common: bool = False  # mass reuse IS the signal (one creative on many throwaway pages)
    identifier: bool = False  # one-to-one ids: never common, always full strength
    level_weights: tuple[tuple[str, float], ...] = ()  # weight from a higher link level up, e.g. (("operator", 1.0),)
    # id kind: (A, B) pairs where type A stands in for type B on an item that has no B of its own
    # (a screenshot shows the domain under the ad but not the landing page): A on that item is compared
    # with B on the other. B may belong to another family; a value both items already share within A or
    # within B is left to its own family (no double counting).
    stand_in: tuple[tuple[str, str], ...] = ()
    describe: str = ""

    def scale_at(self, level: str) -> float:
        """Factor on this family's contribution at a link level (1.0 unless level_weights says otherwise)."""
        best = None
        for lvl, w in self.level_weights:
            if LEVEL_RANK[lvl] <= LEVEL_RANK[level] and (best is None or LEVEL_RANK[lvl] > LEVEL_RANK[best[0]]):
                best = (lvl, w)
        return best[1] / self.weight if best and self.weight else 1.0


@dataclass
class Config:
    families: dict[str, Family]
    scoring: dict
    thresholds: dict
    registry: dict
    type_to_family: dict[str, str]
    guard: dict = field(default_factory=dict)
    path: str = ""
    # level -> {any_of: families of which one must contribute, when_both: feature types both items
    # must carry for the rule to apply}; a strong key counts only when something independent backs it
    requires: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: str) -> Config:
        with open(path, "rb") as fh:
            raw = tomllib.load(fh)
        fams = {}
        for name, r in raw["relations"].items():
            fams[name] = Family(
                name=name,
                tier=r["tier"],
                weight=float(r["weight"]),
                kind=r["kind"],
                features=tuple(r.get("features", ())),
                source=r.get("source"),
                floor=float(r.get("floor", 0.0)),
                ceiling=float(r.get("ceiling", 1.0)),
                corroboration_only=bool(r.get("corroboration_only", False)),
                infrastructure=bool(r.get("infrastructure", False)),
                conflict_features=tuple(r.get("conflict_features", ())),
                conflict_weight=float(r.get("conflict_weight", 0.0)),
                conflict_veto=bool(r.get("conflict_veto", False)),
                min_shared=int(r.get("min_shared", 1)),
                exempt_from_common=bool(r.get("exempt_from_common", False)),
                identifier=bool(r.get("identifier", False)),
                level_weights=tuple((k, float(v)) for k, v in r.get("level_weights", {}).items()),
                stand_in=tuple((str(x), str(y)) for x, y in r.get("stand_in", ())),
                describe=r.get("describe", ""),
            )
            if fams[name].tier not in LEVEL_RANK:
                raise ValueError(f"relation {name}: unknown tier {fams[name].tier}")
            if fams[name].stand_in and fams[name].kind != "id":
                raise ValueError(f"relation {name}: stand_in pairs are defined for id families only")
        t2f = {}
        for f in fams.values():
            for t in f.features:
                if t in t2f:
                    raise ValueError(f"feature type {t} mapped to both {t2f[t]} and {f.name}")
                t2f[t] = f.name
        requires = {
            lvl: dict(any_of=set(v.get("any_of", ())), when_both=set(v.get("when_both", ())))
            for lvl, v in raw.get("requires", {}).items()
        }
        for lvl, r in requires.items():
            if lvl not in LEVEL_RANK or r["any_of"] - set(fams):
                raise ValueError(f"requires.{lvl}: unknown level or families {sorted(r['any_of'] - set(fams))}")
        return cls(
            fams,
            raw["scoring"],
            raw["thresholds"],
            raw.get("registry", {}),
            t2f,
            raw.get("guard", {}),
            os.path.abspath(path),
            requires,
        )
