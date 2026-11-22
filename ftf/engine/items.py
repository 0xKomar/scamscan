"""Items: feature records loaded from disk, enriched (RDAP, generic features, narrative) and visually de-duplicated."""

from __future__ import annotations

import datetime as dt
import glob
import itertools
import json
import os
import re
from dataclasses import dataclass, field

from ftf.engine.config import VISUAL_TYPES
from ftf.models.records import FeatureRecord, VisualHash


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
            # stamps without a zone are UTC by convention; made aware on the next line
            t = dt.datetime.fromisoformat(stamp) if fmt is None else dt.datetime.strptime(stamp, fmt)  # noqa: DTZ007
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
            items.append(item_from_record(json.load(fh)))
    return items


def item_from_record(raw: dict) -> Item:
    """One feature record (JSON dict) as an Item."""
    rec = FeatureRecord.model_validate(raw)
    observed = None
    for _, stamp in rec.timestamps:
        if "ambiguous" in stamp:
            continue
        observed = _parse_time(stamp)
        if observed:
            break
    feats = {t: set(v) for t, v in rec.features.items()}
    domain = next(iter(sorted(feats.get("page_reg_domain", ()))), None)
    return Item(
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
        for t in (*HOST_TYPES, "server_ip"):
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


VisualPool = list[tuple[str, int, int | None, int]]  # (kind, pHash, dHash or None, cluster root) per image


def _visual_entries(it: Item) -> list[tuple[str, int, int | None]]:
    if it.visual_hashes:
        return [(v.kind, int(v.phash, 16), int(v.dhash, 16) if v.dhash else None) for v in it.visual_hashes]
    return [(t.removesuffix("_phash"), int(h, 16), None) for t in VISUAL_TYPES for h in it.features.get(t, ())]


def _same_image(pa: int, da: int | None, pb: int, db: int | None, max_distance: int, pair_max: int) -> bool:
    if da is not None and db is not None:
        return (pa ^ pb).bit_count() <= pair_max and (da ^ db).bit_count() <= pair_max
    return (pa ^ pb).bit_count() <= max_distance


def _add_visual_value(it: Item, root: int | str, kind: str) -> None:
    value = f"visual#{root} ({kind})"
    it.features.setdefault("visual_phash", set()).add(value)
    if kind in ("image", "screenshot"):  # still images only: video frames repeat within one ad
        it.features.setdefault("visual_reuse", set()).add(value)


def attach_visual_ids(new_items: list[Item], pool: VisualPool, max_distance: int, pair_max: int = 12) -> None:
    """Give new items the visual cluster ids of the corpus images they match (pool from merge_visual_hashes).

    Pairwise the same as re-running merge_visual_hashes over corpus + new items: a new image shares a
    value with every corpus image of the same kind in any cluster it matches; new images that match
    nothing in the corpus are compared among themselves.
    """
    fresh: list[tuple[Item, str, int, int | None, str]] = []
    for it in new_items:
        for k, (kind, p, d) in enumerate(_visual_entries(it)):
            roots = {root for _, bp, bd, root in pool if _same_image(p, d, bp, bd, max_distance, pair_max)}
            label = f"new-{it.id}-{k}"
            for other_it, _, op, od, olabel in fresh:
                if other_it is not it and _same_image(p, d, op, od, max_distance, pair_max):
                    label = olabel
                    break
            fresh.append((it, kind, p, d, label))
            for root in sorted(roots):
                _add_visual_value(it, root, kind)
            if not roots:
                _add_visual_value(it, label, kind)


def merge_visual_hashes(items: list[Item], max_distance: int, pair_max: int = 12) -> VisualPool:
    """Group near-identical images across the corpus into shared ids.

    Records that carry both hashes (pHash and dHash per image, already filtered
    for size and entropy by the extractor) match when BOTH distances are at most
    `pair_max`; on the sample this gave 19 of 19 true pairs and no false ones.
    Older records with a pHash only fall back to pHash <= `max_distance`.
    """
    pool = []  # (item, kind, phash int, dhash int or None)
    for it in items:
        if it.visual_hashes:
            pool.extend((it, v.kind, int(v.phash, 16), int(v.dhash, 16) if v.dhash else None) for v in it.visual_hashes)
        else:
            pool.extend(
                (it, t.removesuffix("_phash"), int(h, 16), None) for t in VISUAL_TYPES for h in it.features.get(t, ())
            )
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
    out: VisualPool = []
    for n, (it, kind, p, d) in enumerate(pool):
        _add_visual_value(it, find(n), kind)
        out.append((kind, p, d, find(n)))
    return out
