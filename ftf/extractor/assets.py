"""Page files: saved ``*_files`` folders, page-capture ``resources/``, HAR response bodies, MHTML parts.

Each file is hashed (SHA-256); files recognised as public libraries (by host,
name or licence banner) are counted separately so that two pages sharing jQuery
do not look related. Images additionally get a filtered perceptual hash and a
provenance check. CSS and JS bodies feed fuzzy hashes of the page code.
"""

from __future__ import annotations

import email
import email.policy
import logging
import os
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import ppdeep
import tlsh

from ftf.extractor import images
from ftf.extractor.common import Record, is_public_host, norm_asset_name, sha256
from ftf.extractor.page import LIB_RE

log = logging.getLogger(__name__)

LIB_CONTENT = re.compile(
    rb"(jQuery v\d|Swiper \d|sweetalert2|Facebook Pixel|@license|Copyright \(c\) .*Google|"
    rb"hls\.js|shaka|lazySizes|Embla|Font Awesome|\(c\) jQuery)",
    re.I,
)
MAX_ASSET_BYTES = 64 << 20  # larger files (videos) are hashed by the media stage, not read here


@dataclass
class Asset:
    name: str
    body: bytes
    host: str | None
    origin: str  # saved | capture | har | mhtml
    path: str | None  # file on disk, when there is one
    url: str | None = None  # where it was loaded from (MHTML Content-Location, HAR request URL)


def files_in(folder: str, origin: str) -> list[Asset]:
    out = []
    for dp, dn, fn in os.walk(folder):
        dn.sort()
        for f in sorted(fn):
            p = os.path.join(dp, f)
            if os.path.islink(p) or os.path.getsize(p) > MAX_ASSET_BYTES:
                continue
            with open(p, "rb") as fh:
                out.append(Asset(f, fh.read(), None, origin, p))
    return out


def mhtml_parts(raw: bytes) -> tuple[str | None, bytes | None, list[Asset]]:
    """(page URL, main HTML, other parts) of an MHTML archive (RFC 2557 multipart/related)."""
    msg = email.message_from_bytes(raw, policy=email.policy.compat32)
    page_url = msg.get("Snapshot-Content-Location")
    html, assets = None, []
    for part in msg.walk():
        if part.is_multipart():
            continue
        body = part.get_payload(decode=True) or b""
        loc = part.get("Content-Location") or ""
        if html is None and part.get_content_type() == "text/html":
            html, page_url = body, page_url or loc
            continue
        name = urlparse(loc).path.rsplit("/", 1)[-1] or "part"
        assets.append(Asset(name, body, urlparse(loc).netloc.lower() or None, "mhtml", None, loc or None))
    return page_url, html, assets


def is_library(name: str, body: bytes | None, host: str | None) -> bool:
    if host and is_public_host(host):
        return True
    if LIB_RE.search(os.path.basename(name)):
        return True
    return body is not None and bool(LIB_CONTENT.search(body[:3000]))


def disguised_js(assets: list[Asset]) -> list[str]:
    """JS files that look like a library only by their file name (e.g. a kit script saved as lazysizes.min.js):
    not from a public host and without a library banner. Kit features read them; asset hashes do not."""
    out = []
    for a in assets:
        name = norm_asset_name(a.name)
        if len(a.body) < 64 or (a.host and is_public_host(a.host)) or not LIB_RE.search(os.path.basename(name)):
            continue
        if LIB_CONTENT.search(a.body[:3000]) or not _is_js(name, a.body):
            continue
        out.append(a.body.decode("utf-8", "replace"))
    return out


def _is_css(name: str, body: bytes) -> bool:
    low = name.lower()
    return low.endswith(".css") or (
        low.endswith("css2")
        and b"{" in body[:400]
        and body[:200].lstrip().startswith((b"@", b":root", b"*", b"body", b"html", b"."))
    )


def _is_js(name: str, body: bytes) -> bool:
    low = name.lower()
    head = body[:20].lstrip()
    return (
        (low.endswith(".js") or b"function" in body[:2000])
        and not low.endswith((".html", ".htm"))
        and not head.startswith(b"<")
    )


def asset_features(
    rec: Record, assets: list[Asset], rel, icon_names: set[str] = frozenset()
) -> tuple[list[str], list[str]]:
    """Asset hashes, favicon hash + pHash, filtered image pHash (SVGs rasterized), provenance.
    `icon_names` are normalised file names the page declares as <link rel=icon>. Returns (css texts, js texts)."""
    css, js, seen, n_lib = [], [], set(), 0
    rec.info["n_asset_files"] = len(assets)
    for a in assets:
        if len(a.body) < 64:
            continue
        name = norm_asset_name(a.name)
        digest = sha256(a.body)
        if is_library(name, a.body, a.host):
            n_lib += 1
            rec.add("asset_sha256_library", digest[:20])
            continue
        if digest in seen:
            continue
        seen.add(digest)
        rec.add("asset_sha256", digest[:20])
        if _is_css(name, a.body):
            css.append(a.body.decode("utf-8", "replace"))
        elif _is_js(name, a.body):
            js.append(a.body.decode("utf-8", "replace"))
        label = rel(a.path) if a.path else f"{a.origin}:{a.name}"
        if images.is_svg(name, a.body):
            svg_asset(rec, a.body, label)
        elif images.is_image_bytes(name, a.body):
            image_asset(rec, a.body, label)
        if re.search(r"favicon|\.ico$", name.lower()) or name in icon_names:
            favicon(rec, a.body, digest)
    rec.info["n_library_assets"] = n_lib
    return css, js


def favicon(rec: Record, body: bytes, digest: str | None = None) -> None:
    """Exact hash and perceptual hash (survives re-encoding, ICO <-> PNG, resizing) of a page icon."""
    rec.add("favicon_sha256", (digest or sha256(body))[:20])
    rec.add("favicon_phash", images.icon_phash(body))


def svg_asset(rec: Record, body: bytes, label: str) -> None:
    """pHash/dHash of a rasterized SVG (often a brand logo); one-colour UI icons are filtered out by entropy."""
    im = images.rasterize_svg(body)
    vh = images.visual_hash(im, images.SVG_MIN_ENTROPY) if im is not None else None
    if vh:
        rec.add("image_phash", vh.phash)
        rec.info.setdefault("visual_hashes", []).append(
            dict(kind="image", source=label, phash=vh.phash, dhash=vh.dhash, size=[vh.width, vh.height])
        )


def image_asset(rec: Record, body: bytes, label: str) -> None:
    """Filtered pHash (image_phash) and provenance features of one page image."""
    try:
        im = images.load_image(body)
        add_provenance(rec, images.provenance(body, im), label)
        vh = images.visual_hash(images.to_rgb(im))
    except Exception as exc:  # noqa: BLE001  truncated or exotic formats: no visual features for this image only
        log.debug("image_asset_unreadable label=%s error=%s", label, exc)
        return
    if vh:
        rec.add("image_phash", vh.phash)
        rec.info.setdefault("visual_hashes", []).append(
            dict(kind="image", source=label, phash=vh.phash, dhash=vh.dhash, size=[vh.width, vh.height])
        )


def add_provenance(rec: Record, prov: dict, label: str) -> None:
    for g in prov["c2pa"]:
        rec.add("c2pa_generator", g)
    for s in prov["software"]:
        rec.add("editing_software", s)
    if prov["c2pa"] or prov["software"] or prov["ai"]:
        rec.info.setdefault("provenance", []).append(
            dict(source=label, c2pa=sorted(prov["c2pa"]), software=sorted(prov["software"]), ai_generated=prov["ai"])
        )


def normalised_page_source(txt: str) -> str:
    """Page source without the save comment, *_files prefixes, save suffixes and the per-visit aio object."""
    norm = re.sub(r"<!-- saved from url=.*?-->", "", txt)
    norm = re.sub(r"\./[^\"']*?_files/", "./", norm)
    norm = re.sub(r"\.(pobrane|pobierz)", "", norm)
    return re.sub(r"window\.aio\s*=\s*JSON\.parse\('.*?'\)\s*;", "", norm, flags=re.S)


def fuzzy_hashes(page_source: str | None, css: list[str], js: list[str]) -> dict:
    """ssdeep and TLSH of the normalised HTML and of the concatenated non-library CSS and JS."""
    out = {}
    for key, text in (
        ("html", normalised_page_source(page_source) if page_source else None),
        ("css", "\n".join(sorted(css)) if css else None),
        ("js", "\n".join(sorted(js)) if js else None),
    ):
        if text:
            out[f"{key}_ssdeep"] = ppdeep.hash(text)
            out[f"{key}_tlsh"] = tlsh.hash(text.encode("utf-8", "replace")) or None
    return out
