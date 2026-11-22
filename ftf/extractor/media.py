"""Screenshots, screen recordings, ad videos and yt-dlp metadata of an item.

Screenshot and video analyses are cached as JSON under ``<out>/cache/`` keyed by
the file's SHA-256 and an analysis version, so a re-run only decodes new files.
OCR text is appended to the item text (so text similarity sees it); fields that
OCR reads reliably become typed features (see ocr.ad_fields).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import subprocess
import threading

from ftf.extractor import audio, images, ocr, video
from ftf.extractor.assets import add_provenance
from ftf.extractor.common import Record, file_sha256, reg_domain

log = logging.getLogger(__name__)

SCREENSHOT_VERSION = 1
VIDEO_VERSION = 1
AUDIO_VERSION = 1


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
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"  # two threads may compute the same file
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False)
    os.replace(tmp, path)
    return res


# ---------------------------------------------------------------- warming the cache in parallel
# extract.extract_item runs these in a small thread pool before the (sequential) feature pass, which then
# reads the same cache entries: the record is built exactly as before, only the slow analyses of one
# item (video decoding and OCR, screenshot OCR, page-image OCR, identification) overlap.


def warm_screenshot(path: str, cache_dir: str) -> None:
    cached(cache_dir, "image", file_sha256(path), SCREENSHOT_VERSION, lambda: analyse_screenshot(path))


def warm_page_image(path: str, digest: str, cache_dir: str) -> None:
    if ocr.available():
        cached(cache_dir, "pageimg", digest, PAGE_IMAGE_VERSION, lambda: analyse_page_image(path))


def warm_video(path: str, cache_dir: str, kind: str) -> None:
    digest = file_sha256(path)
    cached(cache_dir, "video", digest, VIDEO_VERSION, lambda: video.analyse(path, _identify_side(path, kind)))
    cached(cache_dir, "audio", digest, AUDIO_VERSION, lambda: audio.analyse(path))


# ---------------------------------------------------------------- analyses (cacheable, no Record access)


def analyse_screenshot(path: str) -> dict:
    """Visual hash, provenance and OCR lines of one screenshot."""
    with open(path, "rb") as fh:
        raw = fh.read()
    im = images.load_image(raw)
    prov = images.provenance(raw, im)
    rgb = images.to_rgb(im)
    vh = images.visual_hash(rgb)
    res = dict(
        size=list(rgb.size),
        phash=vh.phash if vh else None,
        dhash=vh.dhash if vh else None,
        provenance=dict(c2pa=sorted(prov["c2pa"]), software=sorted(prov["software"]), ai=prov["ai"]),
        ocr={},
    )
    if ocr.available():
        grey = ocr.prepare_screenshot(rgb)
        res["ocr"] = ocr.lines_to_json(ocr.run_tesseract(grey), grey.height, rgb.height > 1.5 * rgb.width)
    return res


def analyse_page_image(path: str) -> dict:
    """OCR lines of one image saved with a page (banner, product shot, fake article photo)."""
    rgb = images.to_rgb(images.load_image(path))
    grey = ocr.prepare_screenshot(rgb)
    return dict(size=list(rgb.size), ocr=ocr.lines_to_json(ocr.run_tesseract(grey), grey.height, False))


# ---------------------------------------------------------------- applying results to a record


def add_ocr_text(rec: Record, lines: list[str]) -> None:
    """Append OCR text to the record and add its creative-text shingles (same function as for Ad Library ads).
    Platform chrome lines (Ad Library card, feed buttons, comment forms) are dropped before shingling."""

    text = "\n".join(ln for ln in lines if ln)
    if not text:
        return
    rec.ocr.append(text)
    for g in ocr.creative_shingles("\n".join(ocr.creative_lines(text.splitlines()))):
        rec.add("ocr_shingle", g)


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
        rec.timestamp(
            "media.filename",
            f"{m.group(3)}-{m.group(1)}-{m.group(2)} {m.group(4)}{m.group(5)}{m.group(6)} (ambiguous d/m)",
        )


def screenshot_features(rec: Record, path: str, rel: str, cache_dir: str, page_urls: list[str]) -> None:
    digest = file_sha256(path)
    rec.source("media", rel)
    rec.add("media_sha256", digest[:20])
    filename_timestamps(rec, path)
    res = cached(cache_dir, "image", digest, SCREENSHOT_VERSION, lambda: analyse_screenshot(path))
    if res["phash"]:
        rec.add("screenshot_phash", res["phash"])
        rec.info.setdefault("visual_hashes", []).append(
            dict(kind="screenshot", source=rel, phash=res["phash"], dhash=res["dhash"], size=res["size"])
        )
    prov = res["provenance"]
    add_provenance(rec, dict(c2pa=set(prov["c2pa"]), software=set(prov["software"]), ai=prov["ai"]), rel)
    text = ocr.readable_text(ocr.lines_from_json(res["ocr"]))
    rec.texts.append("\n".join(text))
    add_ocr_text(rec, text)
    fields = apply_ad_fields(rec, res["ocr"], page_urls)
    rec.info["media"].append(dict(file=rel, kind="image", phash=res["phash"], ocr_lines=len(text), ocr_fields=fields))


def video_features(
    rec: Record, path: str, rel: str, cache_dir: str, page_urls: list[str], run_video: bool, kind: str = "video"
) -> None:
    """Frame hashes, on-screen text, ad fields and provenance of one video (skipped analysis with --no-video)."""
    digest = file_sha256(path)
    rec.source("media", rel)
    rec.add("media_sha256", digest[:20])
    filename_timestamps(rec, path)
    if not run_video:
        rec.info["media"].append(dict(file=rel, kind=kind, skipped="--no-video"))
        return
    res = cached(cache_dir, "video", digest, VIDEO_VERSION, lambda: video.analyse(path, _identify_side(path, kind)))
    _apply_video(rec, res, rel, page_urls, kind, **audio_features(rec, path, rel, cache_dir, digest))


def _identify_side(path: str, kind: str) -> tuple[int, int] | None:
    """The frames identify.video_identities will sample from this video (extract.identities: loose videos
    and page videos other than HLS segments), so the video is decoded once for both."""
    from ftf.extractor import identify

    if (kind == "page_video" and path.lower().endswith(".ts")) or not identify.available():
        return None
    return identify.VIDEO_FRAMES, identify.VIDEO_WIDTH


def audio_features(rec: Record, path: str, rel: str, cache_dir: str, digest: str) -> dict:
    """Audio segment keys of one video (cached separately, so video analyses stay valid); summary for info."""
    try:
        res = cached(cache_dir, "audio", digest, AUDIO_VERSION, lambda: audio.analyse(path))
    except Exception as exc:  # noqa: BLE001  audio is optional per video; recorded via rec.error
        rec.error("audio", rel, exc)
        return {}
    return audio.apply(rec, res, rel)


def _apply_video(rec: Record, res: dict, rel: str, page_urls: list[str], kind: str, **extra) -> None:
    for fh in res["frame_hashes"]:
        rec.add("video_frame_phash", fh["phash"])
    rec.info.setdefault("visual_hashes", []).extend(
        dict(kind="video_frame", source=f"{rel}#{fh['frame']}", phash=fh["phash"], dhash=fh["dhash"])
        for fh in res["frame_hashes"]
    )
    prov = res["provenance"]
    add_provenance(rec, dict(c2pa=set(prov["c2pa"]), software=set(prov["software"]), ai=prov["ai"]), rel)
    segments = video.transcript(ocr.lines_from_json(res["ocr"]))
    rec.texts.append("\n".join(segments))
    add_ocr_text(rec, segments)
    fields = apply_ad_fields(rec, res["ocr"], page_urls)
    rec.timestamp("video.creation_time", res.get("creation_time"))
    rec.info["media"].append(
        dict(
            file=rel,
            kind=kind,
            duration=res["duration"],
            n_frames_hashed=len(res["frame_hashes"]),
            region=res["region"],
            ocr_frames=res["ocr_frames"],
            transcript_chars=sum(len(t) for t in segments),
            ocr_fields=fields,
            **extra,
        )
    )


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
        stamp = dt.datetime.fromtimestamp(d["epoch"], dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec.timestamp("ytdlp.epoch", stamp)
    rec.info["ytdlp_extractor"] = d.get("extractor")


# ---------------------------------------------------------------- images saved with a page

PAGE_IMAGE_MIN_SIDE = 200  # smaller images are icons, avatars and buttons
PAGE_IMAGE_MAX = 8  # images read per item, largest first
PAGE_IMAGE_VERSION = 1


def page_image_candidates(assets: list) -> list[tuple[str, str]]:
    """(path, sha256) of the largest distinct on-disk page images with a short side >= PAGE_IMAGE_MIN_SIDE."""
    from ftf.extractor.assets import is_library
    from ftf.extractor.common import norm_asset_name, sha256

    seen, cands = set(), []
    for a in assets:
        if not a.path or images.is_svg(a.name, a.body) or not images.is_image_bytes(norm_asset_name(a.name), a.body):
            continue
        if is_library(norm_asset_name(a.name), a.body, a.host):
            continue
        digest = sha256(a.body)
        if digest in seen:
            continue
        seen.add(digest)
        try:
            w, h = images.load_image(a.body).size  # header only, pixels are not decoded here
        except Exception as exc:  # noqa: BLE001  PIL raises varied errors on undecodable images; skip that one
            log.debug("page_image_unreadable path=%s error=%s", a.path, exc)
            continue
        if min(w, h) >= PAGE_IMAGE_MIN_SIDE:
            cands.append((w * h, a.path, digest))
    cands.sort(key=lambda c: (-c[0], c[1]))
    return [(p, d) for _, p, d in cands[:PAGE_IMAGE_MAX]]


def page_image_features(rec: Record, assets: list, cache_dir: str, rel) -> None:
    """OCR of the largest images in the page's saved files folder; text joins the item text and ocr_shingle."""
    if not ocr.available():
        return
    read = []
    for path, digest in page_image_candidates(assets):
        try:
            res = cached(cache_dir, "pageimg", digest, PAGE_IMAGE_VERSION, lambda p=path: analyse_page_image(p))
        except Exception as exc:  # noqa: BLE001  isolates one image; recorded via rec.error
            rec.error("page image", rel(path), exc)
            continue
        text = ocr.readable_text(ocr.lines_from_json(res["ocr"]))
        if text:
            rec.texts.append("\n".join(text))
            add_ocr_text(rec, text)
        read.append(dict(file=rel(path), size=res["size"], ocr_lines=len(text)))
    if read:
        rec.info["page_images_ocr"] = read


# ---------------------------------------------------------------- HLS playlists (.m3u8 + .ts segments)


def _playlist_segments(path: str) -> list[str]:
    """Segment file names listed in an .m3u8 playlist, in order (URIs reduced to their file name)."""
    from ftf.extractor.common import norm_asset_name

    with open(path, encoding="utf-8", errors="replace") as fh:
        return [norm_asset_name(ln.strip()) for ln in fh if ln.strip() and not ln.startswith("#")]


def group_playlists(paths: list[str]) -> list[tuple[str, list[str]]]:
    """Video units: (label path, files in play order). Segments listed by an .m3u8 next to them form one
    unit labelled with the playlist; every other video is a unit of its own."""
    from ftf.extractor.common import norm_asset_name, strip_save_suffix

    units, used = [], set()
    for d in sorted({os.path.dirname(p) for p in paths}):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        local = {}
        for n in names:
            p = os.path.join(d, n)
            if p in paths:
                local.setdefault(norm_asset_name(n), p)
        for n in names:
            pl = os.path.join(d, n)
            if not strip_save_suffix(n).lower().endswith(".m3u8") or os.path.islink(pl):
                continue
            try:
                segs = [local[s] for s in _playlist_segments(pl) if s in local and local[s] not in used]
            except OSError:
                continue
            if segs:
                used.update(segs)
                units.append((pl, list(dict.fromkeys(segs))))
    units += [(p, [p]) for p in paths if p not in used]
    return sorted(units, key=lambda u: u[0])


def playlist_features(
    rec: Record,
    playlist: str,
    segments: list[str],
    rel,
    cache_dir: str,
    page_urls: list[str],
    run_video: bool,
    kind: str = "page_video",
) -> None:
    """One video from the locally saved segments of a playlist: the MPEG-TS segments are concatenated
    byte-wise (valid for TS) into a temporary file under the cache dir, analysed once, then removed."""
    import hashlib
    import tempfile

    for s in segments:
        rec.source("media", rel(s))
        rec.add("media_sha256", file_sha256(s)[:20])
    if not run_video:
        rec.info["media"].append(dict(file=rel(playlist), kind=kind, segments=len(segments), skipped="--no-video"))
        return
    h = hashlib.sha256()
    for s in segments:
        h.update(file_sha256(s).encode())
    digest = h.hexdigest()
    os.makedirs(cache_dir, exist_ok=True)

    def joined(analyse):
        def compute() -> dict:
            fd, tmp = tempfile.mkstemp(suffix=".ts", dir=cache_dir)
            os.close(fd)
            listing = tmp + ".txt"
            try:
                with open(listing, "w", encoding="utf-8") as fh:
                    fh.writelines("file '" + os.path.abspath(s).replace("'", "'\\''") + "'\n" for s in segments)
                # concat demuxer with stream copy: timestamps continue across segments (no re-encoding)
                r = subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-y",
                        "-f",
                        "concat",
                        "-safe",
                        "0",
                        "-i",
                        listing,
                        "-map",
                        "0",
                        "-c",
                        "copy",
                        "-f",
                        "mpegts",
                        tmp,
                    ],
                    capture_output=True,
                    timeout=600,
                )
                if r.returncode != 0 or not os.path.getsize(tmp):
                    with open(tmp, "wb") as out:  # fallback: MPEG-TS segments can be joined byte-wise
                        for s in segments:
                            with open(s, "rb") as fh:
                                while chunk := fh.read(1 << 20):
                                    out.write(chunk)
                return analyse(tmp)
            finally:
                for p in (tmp, listing):
                    if os.path.exists(p):
                        os.remove(p)

        return compute

    res = cached(cache_dir, "playlist", digest, VIDEO_VERSION, joined(video.analyse))
    try:
        ares = cached(cache_dir, "playlist-audio", digest, AUDIO_VERSION, joined(audio.analyse))
        summary = audio.apply(rec, ares, rel(playlist))
    except Exception as exc:  # noqa: BLE001  audio is optional per playlist; recorded via rec.error
        rec.error("audio", rel(playlist), exc)
        summary = {}
    _apply_video(rec, res, rel(playlist), page_urls, kind, segments=len(segments), **summary)
