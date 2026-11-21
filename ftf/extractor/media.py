"""Screenshots, screen recordings, ad videos and yt-dlp metadata of an item.

Screenshot and video analyses are cached as JSON under ``<out>/cache/`` keyed by
the file's SHA-256 and an analysis version, so a re-run only decodes new files.
OCR text is appended to the item text (so text similarity sees it); fields that
OCR reads reliably become typed features (see ocr.ad_fields).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re

from ftf.extractor import images, ocr, video
from ftf.extractor.assets import add_provenance
from ftf.extractor.common import Record, file_sha256, reg_domain

SCREENSHOT_VERSION = 1
VIDEO_VERSION = 1


def cached(cache_dir: str, kind: str, digest: str, version: int, compute) -> dict:
    """compute() once per file content and analysis version; the result is stored as JSON."""
    path = os.path.join(cache_dir, f"{kind}-{digest}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            res = json.load(fh)
        if res.get("version") == version:
            return res
    res = dict(compute(), version=version)
    os.makedirs(cache_dir, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    return res


# ---------------------------------------------------------------- analyses (cacheable, no Record access)

def analyse_screenshot(path: str) -> dict:
    """Visual hash, provenance and OCR lines of one screenshot."""
    with open(path, "rb") as fh:
        raw = fh.read()
    im = images.load_image(raw)
    prov = images.provenance(raw, im)
    rgb = images.to_rgb(im)
    vh = images.visual_hash(rgb)
    res = dict(size=list(rgb.size), phash=vh.phash if vh else None, dhash=vh.dhash if vh else None,
               provenance=dict(c2pa=sorted(prov["c2pa"]), software=sorted(prov["software"]), ai=prov["ai"]),
               ocr={})
    if ocr.available():
        grey = ocr.prepare_screenshot(rgb)
        res["ocr"] = ocr.lines_to_json(ocr.run_tesseract(grey), grey.height, rgb.height > 1.5 * rgb.width)
    return res


# ---------------------------------------------------------------- applying results to a record

def apply_ad_fields(rec: Record, ocr_res: dict, page_urls: list[str]) -> dict:
    """Typed features from OCR ad fields; returns the fields. A phone URL-bar domain is the landing page,
    so it joins page_urls."""
    if not ocr_res:
        return {}
    fields = ocr.ad_fields(ocr.lines_from_json(ocr_res), ocr_res["height"], ocr_res["portrait"])
    for name in fields.get("advertiser", []):
        rec.add("ad_library_page_name", normalise_name(name))
    for lib_id in fields.get("library_id", []):
        rec.add("ad_library_id", lib_id)
    for day in fields.get("started", []):
        rec.timestamp("ocr.ad_library_started", day)
    for dom in fields.get("display_domain", []):
        rec.add("ad_display_domain", reg_domain(dom))  # OCR often garbles the sub-domain
    for cta in fields.get("cta", []):
        rec.add("cta_text", cta)
    page_urls += [f"https://{dom}/" for dom in fields.get("url_bar", [])]
    return {k: sorted(v) for k, v in fields.items() if v}


def normalise_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def filename_timestamps(rec: Record, path: str) -> None:
    """Capture time from screenshot / recording names (Windows 'Zrzut ekranu YYYY-MM-DD HHMMSS', iOS MM-DD-YYYY)."""
    base = os.path.basename(path)
    m = re.search(r"(20\d\d-\d\d-\d\d)[ _](\d{6})", base)
    if m:
        rec.timestamp("media.filename", f"{m.group(1)} {m.group(2)}")
    m = re.search(r"(\d\d)-(\d\d)-(20\d\d) (\d\d)-(\d\d)-(\d\d)", base)
    if m:
        rec.timestamp("media.filename", f"{m.group(3)}-{m.group(1)}-{m.group(2)} "
                                        f"{m.group(4)}{m.group(5)}{m.group(6)} (ambiguous d/m)")


def screenshot_features(rec: Record, path: str, rel: str, cache_dir: str, page_urls: list[str]) -> None:
    digest = file_sha256(path)
    rec.source("media", rel)
    rec.add("media_sha256", digest[:20])
    filename_timestamps(rec, path)
    res = cached(cache_dir, "image", digest, SCREENSHOT_VERSION, lambda: analyse_screenshot(path))
    if res["phash"]:
        rec.add("screenshot_phash", res["phash"])
        rec.info.setdefault("visual_hashes", []).append(dict(kind="screenshot", source=rel, phash=res["phash"],
                                                             dhash=res["dhash"], size=res["size"]))
    prov = res["provenance"]
    add_provenance(rec, dict(c2pa=set(prov["c2pa"]), software=set(prov["software"]), ai=prov["ai"]), rel)
    text = ocr.readable_text(ocr.lines_from_json(res["ocr"]))
    rec.texts.append("\n".join(text))
    fields = apply_ad_fields(rec, res["ocr"], page_urls)
    rec.info["media"].append(dict(file=rel, kind="image", phash=res["phash"], ocr_lines=len(text), ocr_fields=fields))


def video_features(rec: Record, path: str, rel: str, cache_dir: str, page_urls: list[str], run_video: bool,
                   kind: str = "video") -> None:
    """Frame hashes, on-screen text, ad fields and provenance of one video (skipped analysis with --no-video)."""
    digest = file_sha256(path)
    rec.source("media", rel)
    rec.add("media_sha256", digest[:20])
    filename_timestamps(rec, path)
    if not run_video:
        rec.info["media"].append(dict(file=rel, kind=kind, skipped="--no-video"))
        return
    res = cached(cache_dir, "video", digest, VIDEO_VERSION, lambda: video.analyse(path))
    for fh in res["frame_hashes"]:
        rec.add("video_frame_phash", fh["phash"])
    rec.info.setdefault("visual_hashes", []).extend(
        dict(kind="video_frame", source=f"{rel}#{fh['frame']}", phash=fh["phash"], dhash=fh["dhash"])
        for fh in res["frame_hashes"])
    prov = res["provenance"]
    add_provenance(rec, dict(c2pa=set(prov["c2pa"]), software=set(prov["software"]), ai=prov["ai"]), rel)
    segments = video.transcript(ocr.lines_from_json(res["ocr"]))
    rec.texts.append("\n".join(segments))
    fields = apply_ad_fields(rec, res["ocr"], page_urls)
    rec.timestamp("video.creation_time", res.get("creation_time"))
    rec.info["media"].append(dict(file=rel, kind=kind, duration=res["duration"], n_frames_hashed=len(res["frame_hashes"]),
                                  region=res["region"], ocr_frames=res["ocr_frames"],
                                  transcript_chars=sum(len(t) for t in segments), ocr_fields=fields))


def ytdlp_features(rec: Record, path: str, rel: str) -> None:
    """Meta Ad Library page id/name, library id, title and download time from a yt-dlp .info.json."""
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    rec.source("info", rel)
    rec.add("ad_library_page_id", d.get("playlist_uploader_id") or d.get("uploader_id"))
    name = d.get("playlist_uploader") or d.get("uploader")
    rec.add("ad_library_page_name", normalise_name(name) if name else None)
    rec.add("ad_library_id", d.get("playlist_id"))
    rec.add("title", d.get("title"))
    rec.info["title"] = rec.info["title"] or d.get("title") or ""
    if d.get("epoch"):
        stamp = dt.datetime.fromtimestamp(d["epoch"], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec.timestamp("ytdlp.epoch", stamp)
    rec.info["ytdlp_extractor"] = d.get("extractor")
