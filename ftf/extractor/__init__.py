"""Feature extraction from scam-ad materials (saved pages, HARs, captures, screenshots, videos).

The command line lives in ftf/extract.py. Modules:

- items:    walk a data root and group files into items; route misfiled HARs.
- har:      parse HAR files (hosts, IPs, response bodies, page URL).
- page:     HTML features (text, trackers, window.aio, Binom, forms, scripts, URLs).
- assets:   page files (saved *_files, capture resources, HAR bodies, MHTML parts).
- urls:     features of the landing URL (domain, parameter schema, ad-platform ids).
- kit:      kit leftovers (pinned CDN repos, intl-tel config, geo-IP, cloakers, build paths) and lead sinks.
- images:   perceptual hashes with a size/entropy filter, provenance metadata.
- ocr:      tesseract wrapper and ad-field parsing (advertiser, CTA, library id, domains).
- video:    frame sampling, ad-region crop, frame hashes, on-screen text, per-file cache.
- coverage: coverage table of feature types x items.

All parsing is local: no network access, no ML models, nothing from the data is executed.
"""

import os as _os
import shutil as _shutil

# External tools (tesseract, ffmpeg, ffprobe, fpcalc, rsvg-convert) are found on PATH. Shells started by
# IDEs or launchers often lack Homebrew's directory, and a missing tool silently switches a feature off
# (no OCR on screenshots). The usual install places are appended, never put first.
for _d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
    if _os.path.isdir(_d) and _d not in _os.environ.get("PATH", "").split(_os.pathsep):
        _os.environ["PATH"] = _os.environ.get("PATH", "") + _os.pathsep + _d

TOOLS = {
    "tesseract": "OCR of screenshots and video frames",
    "ffmpeg": "video frames and audio",
    "ffprobe": "video and audio streams",
    "fpcalc": "audio fingerprints",
}


def missing_tools() -> dict[str, str]:
    """Tools not found on PATH -> what is skipped without them."""
    return {t: why for t, why in TOOLS.items() if _shutil.which(t) is None}
