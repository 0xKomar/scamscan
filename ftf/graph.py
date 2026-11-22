"""Evidence graph: typed relations between items, link levels, campaigns.

Each item is a set of typed feature values. Two items are compared family by
family (see config/relations.toml). A shared value counts in proportion to
how rare it is in the corpus; values that occur in too many items are listed
as "common, ignored" and never scored.

Edges follow a primary/corroboration split: at a given link level only
families of that tier or lower can create an edge. Everything else, and all
families marked corroboration_only, can only strengthen an edge that primary
evidence has already created, and by at most `corroboration_cap` times the
primary weight. A group of items is a connected component of linked edges.
Group confidence = total edge weight / member count, plus a bonus when more
than one relation family supports it.

Design ideas taken from Ledgerhound (typed weighted relations, corroboration-only
relations, diversity bonus, stable campaign ids across runs) and MISP
(over-correlation cap). Only ideas were reused, no code.
"""

from __future__ import annotations

import collections
import datetime as dt
import glob
import itertools
import json
import math
import os
import re
import tomllib
from dataclasses import dataclass, field

from ftf.models.records import FeatureRecord, VisualHash

LEVELS = ("page", "campaign", "operator", "tooling")
LEVEL_RANK = {lvl: n for n, lvl in enumerate(LEVELS)}
VISUAL_TYPES = ("image_phash", "screenshot_phash", "video_frame_phash")


# ---------------------------------------------------------------- config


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
    # optional second opinion for borderline pairs (ftf/judge.py): zone, threshold, levels
    judge: dict = field(default_factory=dict)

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
                describe=r.get("describe", ""),
            )
            if fams[name].tier not in LEVEL_RANK:
                raise ValueError(f"relation {name}: unknown tier {fams[name].tier}")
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
            raw.get("judge", {}),
        )


# ---------------------------------------------------------------- items


@dataclass
class Item:
    id: str
    parent: str
    title: str
    domain: str | None
    observed: dt.datetime | None
    features: dict[str, set[str]]
    text: str = ""
    tags: list[str] = field(default_factory=list)
    sources: dict = field(default_factory=dict)
    registered: dt.datetime | None = None  # domain registration time (RDAP)
    html_tlsh: str | None = None  # TLSH of normalised HTML
    visual_hashes: list[VisualHash] = field(default_factory=list)


def _parse_time(stamp: str) -> dt.datetime | None:
    stamp = stamp.strip().replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d %H:%M:%S"):
        try:
            t = dt.datetime.fromisoformat(stamp) if fmt is None else dt.datetime.strptime(stamp, fmt)
            return t if t.tzinfo else t.replace(tzinfo=dt.UTC)
        except ValueError:
            continue
    return None


# Meta replaces the text of removed ads with this notice; it must not link ads.
_DISABLED_AD_TEXT = re.compile(r"This ad was run by an account or Page we later disabled[^.]*\.?", re.I)


def load_items(features_dir: str) -> list[Item]:
    """Read feature records (one JSON per material), validating each one against FeatureRecord."""
    items = []
    for path in sorted(glob.glob(os.path.join(features_dir, "*.json"))):
        with open(path, encoding="utf-8") as fh:
            rec = FeatureRecord.model_validate(json.load(fh))
        observed = None
        for _, stamp in rec.timestamps:
            if "ambiguous" in stamp:
                continue
            observed = _parse_time(stamp)
            if observed:
                break
        feats = {t: set(v) for t, v in rec.features.items()}
        domain = next(iter(sorted(feats.get("page_reg_domain", ()))), None)
        items.append(
            Item(
                id=rec.id,
                parent=rec.parent or rec.id,
                title=rec.title,
                domain=domain,
                observed=observed,
                features=feats,
                text=_DISABLED_AD_TEXT.sub(" ", rec.text),
                tags=rec.tags,
                sources=rec.sources,
                visual_hashes=rec.visual_hashes,
            )
        )
    return items


def enrich_with_rdap(items: list[Item], rdap_path: str | None) -> None:
    """Add registrar+NS and registration-day features from saved RDAP results."""
    if not rdap_path or not os.path.exists(rdap_path):
        return
    with open(rdap_path, encoding="utf-8") as fh:
        rdap = json.load(fh)
    for it in items:
        rec = rdap.get(it.domain or "")
        if not rec or rec.get("status") != 200:
            continue
        registrar = "|".join(rec.get("registrar") or [])
        ns = ",".join(sorted(n.lower().rstrip(".") for n in rec.get("ns") or []))
        if registrar and ns:
            it.features.setdefault("registrar_ns", set()).add(f"{registrar} / {ns}")
        reg = (rec.get("events") or {}).get("registration")
        if reg:
            it.registered = _parse_time(reg)


def _source_path(data_root: str, rel: str) -> str:
    """Prototype records annotate re-routed files ("x.har [ROUTED]"); strip the note."""
    return os.path.join(data_root, re.sub(r"\s+\[[^\]]+\]$", "", rel))


HOST_TYPES = ("har_host", "third_party_host", "referenced_host", "cloaker_domain")


def drop_shared_infrastructure(items: list[Item]) -> None:
    """Remove public CDN, ad-tech and analytics hosts and anycast CDN addresses from host and IP features."""
    from ftf.generic import is_shared_host, is_shared_ip

    platform_apex = re.compile(r"^(blogspot\.[a-z.]+|r2\.dev)$")  # tenant sites share these as "registered domain"
    for it in items:
        if "page_reg_domain" in it.features:
            it.features["page_reg_domain"] = {d for d in it.features["page_reg_domain"] if not platform_apex.match(d)}
            if not it.features["page_reg_domain"]:
                del it.features["page_reg_domain"]
        for t in HOST_TYPES + ("server_ip",):
            if t in it.features:
                it.features[t] = {h for h in it.features[t] if not is_shared_host(h) and not is_shared_ip(h)}
                if not it.features[t]:
                    del it.features[t]


def enrich_generic(items: list[Item], data_root: str | None) -> None:
    """Add kit-agnostic features computed from the raw HTML and HAR (see ftf.generic)."""
    from ftf import generic
    from ftf.narrative import narrative_features

    drop_shared_infrastructure(items)
    for it in items:
        shape = generic.domain_shape(it.domain)
        if shape:
            it.features.setdefault("domain_shape", set()).add(shape)
        for t, vals in narrative_features(it.title, it.text).items():
            it.features.setdefault(t, set()).update(vals)
        if not data_root:
            continue
        for rel in it.sources.get("html") or []:
            path = _source_path(data_root, rel)
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                html = fh.read()
            it.features.setdefault("tracking_id", set()).update(generic.tracking_ids(html))
            sk = generic.dom_skeleton(html)
            if sk:
                it.features.setdefault("dom_skeleton_hash", set()).add(sk)
            it.html_tlsh = it.html_tlsh or generic.html_tlsh(html)
        for rel in it.sources.get("har") or []:
            path = _source_path(data_root, rel)
            if not os.path.exists(path):
                continue
            try:
                shapes = generic.har_shapes(path, it.domain)
            except (ValueError, KeyError) as exc:
                it.features.setdefault("_errors", set()).add(f"har {rel}: {exc}")
                continue
            for t, vals in shapes.items():
                it.features.setdefault(t, set()).update(vals)
        for t in [t for t, v in it.features.items() if not v]:
            del it.features[t]


def merge_visual_hashes(items: list[Item], max_distance: int, pair_max: int = 12) -> None:
    """Group near-identical images across the corpus into shared ids.

    Records that carry both hashes (pHash and dHash per image, already filtered
    for size and entropy by the extractor) match when BOTH distances are at most
    `pair_max`; on the sample this gave 19 of 19 true pairs and no false ones.
    Older records with a pHash only fall back to pHash <= `max_distance`.
    """
    pool = []  # (item, kind, phash int, dhash int or None)
    for it in items:
        if it.visual_hashes:
            for v in it.visual_hashes:
                pool.append((it, v.kind, int(v.phash, 16), int(v.dhash, 16) if v.dhash else None))
        else:
            for t in VISUAL_TYPES:
                for h in it.features.get(t, ()):
                    pool.append((it, t.split("_")[0], int(h, 16), None))
    parent = list(range(len(pool)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in itertools.combinations(range(len(pool)), 2):
        pa, da, pb, db = pool[a][2], pool[a][3], pool[b][2], pool[b][3]
        if da is not None and db is not None:
            same = (pa ^ pb).bit_count() <= pair_max and (da ^ db).bit_count() <= pair_max
        else:
            same = (pa ^ pb).bit_count() <= max_distance
        if same:
            parent[find(a)] = find(b)
    for n, (it, kind, _, _) in enumerate(pool):
        value = f"visual#{find(n)} ({kind})"
        it.features.setdefault("visual_phash", set()).add(value)
        if kind in ("image", "screenshot"):  # still images only: video frames repeat within one ad
            it.features.setdefault("visual_reuse", set()).add(value)


# ---------------------------------------------------------------- similarities

_WORD = re.compile(r"\w{3,}", re.UNICODE)


def _shingles(tags: list[str], k: int = 8) -> set[int]:
    return {hash(tuple(tags[n : n + k])) for n in range(max(0, len(tags) - k + 1))}


class Similarities:
    """Corpus-level text (TF-IDF cosine) and DOM-structure (tag shingles) similarity."""

    def __init__(self, items: list[Item], containment_min_words: int = 0, stemming: bool = False):
        self.items = {it.id: it for it in items}
        docs = {it.id: _WORD.findall(it.text.lower()) for it in items if len(it.text) > 50}
        if stemming:
            from ftf.narrative import fold, stem

            docs = {iid: [stem(fold(w)) for w in words] for iid, words in docs.items()}
        df = collections.Counter()
        grams = {}
        for iid, words in docs.items():
            g = collections.Counter(words + [a + " " + b for a, b in zip(words, words[1:])])
            grams[iid] = g
            df.update(g.keys())
        n = max(len(docs), 1)
        self.vec = {}
        for iid, g in grams.items():
            v = {w: (1 + math.log(c)) * (math.log((1 + n) / (1 + df[w])) + 1) for w, c in g.items()}
            norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
            self.vec[iid] = {w: x / norm for w, x in v.items()}
        self.shingles = {it.id: _shingles(it.tags) for it in items if it.tags}
        # word 5-shingles of long texts: a copy with a paragraph added or cut keeps a high
        # containment even when its TF-IDF cosine drops (the "soft twin" case)
        self.word_shingles = {
            iid: {" ".join(w[i : i + 5]) for i in range(len(w) - 4)}
            for iid, w in docs.items()
            if containment_min_words and len(w) >= containment_min_words
        }

    def text(self, a: str, b: str) -> float | None:
        va, vb = self.vec.get(a), self.vec.get(b)
        if va is None or vb is None:
            return None
        if len(va) > len(vb):
            va, vb = vb, va
        cosine = sum(x * vb.get(w, 0.0) for w, x in va.items())
        return max(cosine, self.containment(a, b) or 0.0)

    def containment(self, a: str, b: str) -> float | None:
        """Share of the shorter text's word 5-shingles found in the longer one (long texts only)."""
        sa, sb = self.word_shingles.get(a), self.word_shingles.get(b)
        if not sa or not sb:
            return None
        return len(sa & sb) / min(len(sa), len(sb))

    def tlsh(self, a: str, b: str) -> float | None:
        from ftf.generic import tlsh_similarity

        return tlsh_similarity(self.items[a].html_tlsh, self.items[b].html_tlsh)

    def registration(self, a: str, b: str) -> float | None:
        """1.0 when two domains were registered within an hour, 0.5 within a day."""
        ra, rb = self.items[a].registered, self.items[b].registered
        if ra is None or rb is None or self.items[a].domain == self.items[b].domain:
            return None
        gap = abs((ra - rb).total_seconds())
        return 1.0 if gap <= 3600 else 0.5 if gap <= 86400 else 0.0

    def get(self, source: str, a: str, b: str) -> float | None:
        return {"text": self.text, "structure": self.structure, "tlsh": self.tlsh, "registration": self.registration}[
            source
        ](a, b)

    def structure(self, a: str, b: str) -> float | None:
        sa, sb = self.shingles.get(a), self.shingles.get(b)
        if not sa or not sb:
            return None
        return len(sa & sb) / len(sa | sb)


# ---------------------------------------------------------------- corpus

_PLACEHOLDER = re.compile(r"^\s*(0+|-+|null|none|undefined|nan|n/a|\{\{?[^}]*\}\}?|\[[^\]]*\]|x+)\s*$", re.I)


class Corpus:
    def __init__(self, items: list[Item], cfg: Config):
        self.cfg = cfg
        self.items = {it.id: it for it in items}
        self.n = len(items)
        # Placeholder ids (binom_user_id="0", "{clickid}", "null") are not identities: one such value
        # linked 84 unrelated pages in PhreshPhish because identifiers are never treated as common.
        id_types = {t for t, f in cfg.type_to_family.items() if cfg.families[f].identifier}
        for it in items:
            for t in id_types & set(it.features):
                it.features[t] = {v for v in it.features[t] if not _PLACEHOLDER.match(v.split("=", 1)[-1])}
                if not it.features[t]:
                    del it.features[t]
        # Name-like values compared in a compact form (accents, case, spaces and punctuation removed),
        # so "Pio tr Kuczynski" and "Piotr Kuczyński" are one value.
        compact = set(cfg.scoring.get("compact_values", ()))
        if compact:
            from ftf.narrative import fold

            for it in items:
                for t in compact & set(it.features):
                    it.features[t] = {re.sub(r"[^0-9a-z]", "", fold(v)) or v for v in it.features[t]}
        # How widely a value is used, counted in independent sources (advertiser page, posting
        # account, else site) when scoring.source_keys is set, else in items. One prolific
        # campaign with 40 ads on its own domain does not make that domain "common"; a URL
        # shortener used by 40 unrelated advertisers does.
        source_keys = cfg.scoring.get("source_keys") or []

        dedup = bool(cfg.scoring.get("dedup_sources"))

        def source(it: Item) -> str:
            for k in source_keys:
                vals = it.features.get(k)
                if vals:
                    return f"{k}={min(vals)}"
            # re-captures of one page (same site, same title) are one source, so a duplicate does not
            # double the frequency of everything it carries
            site = sorted(it.features.get("page_reg_domain", ()))
            title = " ".join(it.title.lower().split())
            if dedup and site and len(title) >= 8:
                return f"dup={site[0]}|{title[:120]}"
            return f"item={it.id}"

        df_sets: dict[str, dict[str, set]] = collections.defaultdict(lambda: collections.defaultdict(set))
        sources = set()
        for it in items:
            src = source(it)
            sources.add(src)
            for t, vals in it.features.items():
                for v in vals:
                    df_sets[t][v].add(src)
        self.df: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for t, per in df_sets.items():
            self.df[t].update({v: len(srcs) for v, srcs in per.items()})
        share = cfg.scoring["over_correlation_share"]
        min_items = cfg.scoring["over_correlation_min_items"]
        # limits and rarity are relative to the number of independent sources (= items when unset)
        self.n_sources = len(sources) or 1
        self.common_limit = min(
            max(min_items, math.ceil(share * self.n_sources)), cfg.scoring.get("over_correlation_max_items", 10**9)
        )
        self.judged: dict[tuple[str, str], float] = {}  # filled by ftf.judge when enabled
        self.sim = Similarities(
            items, int(cfg.scoring.get("text_containment_min_words", 0)), bool(cfg.scoring.get("text_stemming", False))
        )
        self.background: dict[str, set[str]] = {}
        bg = cfg.scoring.get("background_common")
        if bg:
            path = bg if os.path.isabs(bg) else os.path.join(os.path.dirname(cfg.path), "..", bg)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    self.background = {t: set(v) for t, v in json.load(fh).items() if not t.startswith("_")}
        self.unmapped = sorted(
            {t for it in items for t in it.features}
            - set(cfg.type_to_family)
            - set(VISUAL_TYPES)
            - {"har_host_all", "asset_sha256_library", "server_ip_shared_infra", "_errors"}
        )

    def _family(self, t: str) -> Family | None:
        return self.cfg.families.get(self.cfg.type_to_family.get(t, ""))

    def is_common(self, t: str, v: str) -> bool:
        fam = self._family(t)
        if fam is not None and (fam.exempt_from_common or fam.identifier):
            return False
        if v in self.background.get(t, ()):
            return True
        return self.df[t][v] >= self.common_limit

    def rarity(self, t: str, v: str) -> float:
        d = self.df[t][v]
        if d <= 0 or self.is_common(t, v):
            return 0.0
        fam = self._family(t)
        if fam is not None and fam.identifier:
            # a page id shared by 200 ads means one prolific owner, not a generic value
            return 1.0
        n = self.n_sources
        if n <= 2:
            return 1.0
        return max(0.0, min(1.0, math.log(n / d) / math.log(n / 2)))


# ---------------------------------------------------------------- pair evidence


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
    cut: bool = False  # removed by the chaining guard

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
        # borderline pair the optional judge said yes to (never overrides a veto)
        p = corpus.judged.get((a.id, b.id) if a.id < b.id else (b.id, a.id)) if corpus.judged else None
        if (
            p is not None
            and not vetoed
            and level in cfg.judge.get("levels", ["campaign"])
            and p >= cfg.judge.get("threshold", 0.5)
        ):
            lift = round(cfg.thresholds[level] - max(primary + corr + bonus - conflict, 0.0), 3)
            hits = list(hits) + [
                Hit("llm_judge", level, False, round(p, 3), lift, [f"p={p:.2f}"], [], "Decisions API: same campaign")
            ]
            fams = fams + ["llm_judge"]
            weight = cfg.thresholds[level]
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


# ---------------------------------------------------------------- graph and groups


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
    strength = collections.Counter()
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


# ---------------------------------------------------------------- assigning a new item


@dataclass
class Assignment:
    item: str
    level: str
    decision: str  # "attach", "ambiguous" or "new"
    group: list[str] | None
    score: float
    runner_up: float
    candidates: list[dict]


def assign(item_id: str, graph: Graph, hit_cache: dict | None = None) -> Assignment:
    """Score one item against the groups of `graph` (which must not contain it)."""
    corpus, level = graph.corpus, graph.level
    new = corpus.items[item_id]
    per_group = []
    for g in graph.groups:
        best = None
        for m in g:
            key = (item_id, m) if item_id < m else (m, item_id)
            hits = hit_cache.get(key) if hit_cache is not None else None
            e = edge_at(new, corpus.items[m], level, corpus, hits)
            if best is None or e.weight > best.weight:
                best = e
        linked_members = sum(
            1
            for m in g
            if edge_at(
                new,
                corpus.items[m],
                level,
                corpus,
                hit_cache.get((item_id, m) if item_id < m else (m, item_id)) if hit_cache is not None else None,
            ).linked
        )
        per_group.append(
            dict(
                group=g,
                score=best.weight,
                linked_members=linked_members,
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


# ---------------------------------------------------------------- stable campaign ids


def match_registry(
    groups: list[list[str]], previous: dict[str, list[str]], jaccard_min: float, prefix: str
) -> tuple[dict[str, list[str]], list[str]]:
    """Keep campaign ids stable across runs; report created, grown, merged and split groups.

    A new group keeps a stored id when enough of the stored members are still in
    it (containment), so a campaign that grows from 11 to 24 ads keeps its id.
    """
    out, events, used = {}, [], set()
    counter = max([int(k.split("-")[-1]) for k in previous if k.split("-")[-1].isdigit()] or [0])
    for g in groups:
        if len(g) < 2:
            continue
        scores = sorted(((len(set(g) & set(m)) / len(set(m)), cid) for cid, m in previous.items() if m), reverse=True)
        overlapping = [cid for j, cid in scores if j > 0]
        best_j, best_id = scores[0] if scores else (0.0, None)
        if best_id and best_j >= jaccard_min and best_id not in used:
            cid = best_id
            if set(g) != set(previous[cid]):
                events.append(f"{cid}: members changed {sorted(previous[cid])} -> {g}")
        else:
            counter += 1
            cid = f"{prefix}-{counter:03d}"
            events.append(f"{cid}: new group {g}")
        if len(overlapping) > 1:
            events.append(f"{cid}: merges previous groups {overlapping}")
        used.add(cid)
        out[cid] = g
    for cid, m in previous.items():
        if cid not in used:
            events.append(f"{cid}: no longer a group (was {m})")
    return out, events
