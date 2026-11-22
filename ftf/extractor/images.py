"""Perceptual hashes and provenance metadata of images.

Hashes: pHash and dHash (imagehash, 64-bit) of images whose shorter side is at
least 200 px and whose grey-level entropy is at least 3.0 bits. On the sample,
that filter followed by pHash <= 12 and dHash <= 12 (or ORB >= 40 inliers) found
19/19 true cross-item near-duplicates with no false ones; without it, small
avatars and flat banners produced most of the false matches.

Provenance: C2PA manifests (JUMBF boxes, CBOR-encoded) carry the generator's
name (``claim_generator`` / ``claim_generator_info.name``) and the acting
software (``softwareAgent.name``); EXIF Software, PNG text chunks and XMP
CreatorTool name the editing software. Both are weak, corroborating features.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass

import imagehash
import numpy as np
from PIL import ExifTags, Image

log = logging.getLogger(__name__)

MIN_SIDE = 200
MIN_ENTROPY = 3.0
# SVG logos are flat by design (1.5-2.6 bits on the sample); one-colour UI icons stay below 1.2
SVG_MIN_ENTROPY = 1.5
SVG_WIDTH = 512
RSVG = shutil.which("rsvg-convert") or next(
    (p for p in ("/opt/homebrew/bin/rsvg-convert", "/usr/bin/rsvg-convert") if os.path.exists(p)), None
)
AI_SOURCE_TYPES = (b"trainedAlgorithmicMedia", b"compositeWithTrainedAlgorithmicMedia", b"algorithmicMedia")
SOFTWARE_EXIF_TAGS = {k for k, v in ExifTags.TAGS.items() if v in ("Software", "ProcessingSoftware")}
# EXIF Software values that name the device OS or a screenshot tool, not an editor
NOT_EDITORS = re.compile(r"^(\d+(\.\d+)*|ios.*|android.*|mac ?os.*|windows.*|screenshot.*|picasa)$", re.I)


@dataclass
class VisualHash:
    phash: str
    dhash: str
    width: int
    height: int
    entropy: float


def grey_entropy(im: Image.Image) -> float:
    g = np.asarray(im.convert("L"))
    hist = np.bincount(g.ravel(), minlength=256) / max(g.size, 1)
    nz = hist[hist > 0]
    return float(-(nz * np.log2(nz)).sum())


def load_image(src: str | bytes) -> Image.Image:
    """Open an image from a path or bytes (lazy: pixels are decoded on first use)."""
    return Image.open(io.BytesIO(src) if isinstance(src, bytes) else src)


def to_rgb(im: Image.Image) -> Image.Image:
    im.seek(0)  # first frame of animations
    if im.mode in ("P", "PA", "LA", "RGBA"):
        im = im.convert("RGBA")  # palette transparency must go through RGBA before RGB
    return im.convert("RGB")


def visual_hash(im: Image.Image, min_entropy: float = MIN_ENTROPY) -> VisualHash | None:
    """pHash/dHash of an image that passes the size/entropy filter, else None."""
    if min(im.size) < MIN_SIDE:
        return None
    ent = grey_entropy(im)
    if ent < min_entropy:
        return None
    return VisualHash(str(imagehash.phash(im)), str(imagehash.dhash(im)), im.width, im.height, round(ent, 2))


def is_svg(name: str, body: bytes) -> bool:
    if re.search(r"\.svgz?$", name, re.I):
        return True
    head = body[:600].lstrip().lower()
    return head.startswith((b"<svg", b"<?xml")) and b"<svg" in head


def rasterize_svg(body: bytes, width: int = SVG_WIDTH) -> Image.Image | None:
    """RGB raster of an SVG (rsvg-convert, else cairosvg if installed, else None), on white, short side >= MIN_SIDE.

    The SVG is passed on stdin and parsed by a renderer only: no browser, no scripts, no external
    references are loaded (rsvg-convert without --unlimited/base URI does not fetch resources)."""
    png = None
    if RSVG:
        try:
            r = subprocess.run(
                [RSVG, "-f", "png", "-b", "white", "-w", str(width)], input=body, capture_output=True, timeout=30
            )
            png = r.stdout if r.returncode == 0 and r.stdout else None
        except (OSError, subprocess.SubprocessError):
            png = None
    if png is None:
        try:
            import cairosvg  # optional; not a dependency

            png = cairosvg.svg2png(bytestring=body, output_width=width, background_color="white", unsafe=False)
        except Exception:  # noqa: BLE001  optional import and varied parser errors; None means not rasterized
            return None
    try:
        im = to_rgb(Image.open(io.BytesIO(png)))
    except Exception:  # noqa: BLE001  PIL raises varied errors on bad input; None means not rasterized
        return None
    short = min(im.size)
    if 0 < short < MIN_SIDE + 56:  # wide logos: upscale so the size filter does not drop them
        k = (MIN_SIDE + 56) / short
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    return im


def icon_phash(body: bytes) -> str | None:
    """pHash of a favicon of any size (ICO: largest frame; SVG rasterized; transparency on white), or None
    when it cannot be decoded or is (nearly) one flat colour."""
    try:
        if is_svg("", body):
            im = rasterize_svg(body, 64)
            if im is None:
                return None
        else:
            im = load_image(body)
            im.load()
            if im.mode in ("P", "PA", "LA", "RGBA") or "transparency" in im.info:
                im = im.convert("RGBA")
                bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
                im = Image.alpha_composite(bg, im)
            im = im.convert("RGB")
    except Exception:  # noqa: BLE001  PIL raises varied errors on bad icons; None means no hash
        return None
    if min(im.size) < 8 or grey_entropy(im) < 0.5:
        return None
    return str(imagehash.phash(im))


def is_image_bytes(name: str, body: bytes) -> bool:
    return (
        bool(re.search(r"\.(png|jpe?g|webp|gif|bmp)$", name, re.I))
        or body[:4] in (b"\x89PNG", b"RIFF", b"GIF8")
        or body[:3] == b"\xff\xd8\xff"
    )


# ---------------------------------------------------------------- provenance


def _cbor_text_after(raw: bytes, key: bytes) -> list[str]:
    """CBOR text strings that directly follow `key` (a CBOR map key) in the byte stream."""
    out = []
    for m in re.finditer(re.escape(key), raw):
        pos = m.end()
        if pos >= len(raw):
            continue
        head = raw[pos]
        if 0x60 <= head <= 0x77:
            n, start = head - 0x60, pos + 1
        elif head == 0x78 and pos + 1 < len(raw):
            n, start = raw[pos + 1], pos + 2
        else:
            continue
        s = raw[start : start + n].decode("utf-8", "replace").strip()
        if s and s.isprintable():
            out.append(s)
    return out


def c2pa_generators(raw: bytes) -> set[str]:
    """Generator and software-agent names from an embedded C2PA manifest."""
    if b"c2pa" not in raw and b"jumb" not in raw:
        return set()
    names = set(_cbor_text_after(raw, b"oclaim_generator"))
    for block in (b"claim_generator_info", b"softwareAgent"):
        for m in re.finditer(re.escape(block), raw):
            names |= set(_cbor_text_after(raw[m.end() : m.end() + 200], b"dname")[:1])
    return {n[:80] for n in names}


def has_ai_source_type(raw: bytes) -> bool:
    return any(t in raw for t in AI_SOURCE_TYPES)


def editing_software(raw: bytes, im: Image.Image | None) -> set[str]:
    """EXIF Software, PNG 'Software' text chunk and XMP CreatorTool values that name an editor."""
    found = set()
    if im is not None:
        try:
            exif = im.getexif()
            found |= {str(exif.get(t)) for t in SOFTWARE_EXIF_TAGS if exif.get(t)}
        except Exception as exc:  # noqa: BLE001  corrupt EXIF must not lose the other sources
            log.debug("exif_unreadable error=%s", exc)
        sw = im.info.get("Software") or im.info.get("software")
        if isinstance(sw, str):
            found.add(sw)
    xmp = re.search(rb"<x:xmpmeta.*?</x:xmpmeta>", raw, re.S)
    if xmp:
        found |= set(re.findall(r'CreatorTool(?:="|>)\s*([^"<]{2,80})', xmp.group(0).decode("utf-8", "replace")))
    return {s.strip()[:60] for s in found if s.strip() and not NOT_EDITORS.match(s.strip())}


def provenance(raw: bytes, im: Image.Image | None) -> dict:
    """{'c2pa': set, 'software': set, 'ai': bool} for one image file."""
    return dict(c2pa=c2pa_generators(raw), software=editing_software(raw, im), ai=has_ai_source_type(raw))
