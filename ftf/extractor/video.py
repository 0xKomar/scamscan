"""Video features: metadata, frame hashes of the ad region, on-screen text, provenance.

Relies on ffmpeg/ffprobe for decoding and on the fact that in a screen recording
of a feed the ad creative is the part of the screen that changes most over time:
the per-pixel standard deviation over sampled frames outlines it, and frames are
cropped to that box (padded) before hashing; plain ad videos keep the full frame.
Burned-in subtitles and captions are read with tesseract on full frames whose
content changed (captions often extend beyond the moving area); repeated lines
are collapsed into one transcript.

Frames are streamed through a pipe, never written to disk. Decoding is slow, so
the caller caches results per file content (see media.cached).
"""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

import imagehash
import numpy as np
from PIL import Image
from scipy import ndimage

from ftf.extractor import images, ocr

MAX_FRAMES = 240  # frames sampled per video (1 fps, or spread evenly over longer videos)
FRAME_WIDTH = 720  # frames are scaled down to at most this width
MAX_OCR_FRAMES = 160  # frames read per video, spread evenly over the changed frames
OCR_CHANGE_BITS = 10  # 256-bit dHash distance below which a frame is "the same text" as the last one read
OCR_WORKERS = min(8, os.cpu_count() or 2)
FRAME_DUP_BITS = 6  # 64-bit pHash distance below which a frame hash is a repeat within the video
EDITORS = re.compile(
    rb"(CapCut|Adobe Premiere[\w .]*|After Effects|DaVinci Resolve|Final Cut[\w ]*|iMovie|InShot|"
    rb"VivaVideo|KineMaster|Filmora|Movavi|Clipchamp|Canva|Camtasia|HandBrake|Runway|HeyGen|"
    rb"Synthesia)"
)


def probe(path: str) -> dict:
    r = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:format_tags:stream=width,height,codec_name,codec_type:stream_tags",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        timeout=120,
    )
    return json.loads(r.stdout or b"{}")


def _tags(meta: dict) -> dict:
    tags = dict((meta.get("format") or {}).get("tags") or {})
    for s in meta.get("streams") or []:
        tags.update({f"stream.{k}": v for k, v in (s.get("tags") or {}).items()})
    return tags


def frames(path: str, duration: float) -> list[np.ndarray]:
    """Grey frames sampled evenly (1 fps, at most MAX_FRAMES), scaled to at most FRAME_WIDTH wide."""
    fps = 1.0 if duration <= MAX_FRAMES else MAX_FRAMES / max(duration, 1.0)
    r = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            path,
            "-an",
            "-sn",
            "-vf",
            f"fps={fps:.4f},scale=w='min({FRAME_WIDTH},iw)':h=-2,format=gray",
            "-frames:v",
            str(MAX_FRAMES),
            "-f",
            "image2pipe",
            "-c:v",
            "pgm",
            "-",
        ],
        capture_output=True,
        timeout=1800,
    )
    return list(_read_pgm_stream(r.stdout))


def _read_pgm_stream(data: bytes):
    pos = 0
    header = re.compile(rb"P5\s+(\d+)\s+(\d+)\s+(\d+)\s")
    while pos < len(data):
        m = header.match(data, pos)
        if not m:
            return
        w, h = int(m.group(1)), int(m.group(2))
        start = m.end()
        if start + w * h > len(data):
            return
        yield np.frombuffer(data, np.uint8, w * h, start).reshape(h, w)
        pos = start + w * h


def ad_region(fr: list[np.ndarray]) -> tuple[int, int, int, int] | None:
    """Box (x0, y0, x1, y1) of the area that changes over time, or None to keep the full frame."""
    if len(fr) < 4:
        return None
    step = max(1, len(fr) // 60)
    stack = np.stack([f[::4, ::4] for f in fr[::step]]).astype(np.float32)
    moving = ndimage.binary_closing(stack.std(0) > 12, structure=np.ones((7, 7)))
    rows, cols = np.where(moving.mean(1) > 0.2)[0], np.where(moving.mean(0) > 0.2)[0]
    if not len(rows) or not len(cols):
        return None
    h, w = fr[0].shape
    px, py = w // 10, h // 20
    box = (
        max(0, int(cols.min()) * 4 - px),
        max(0, int(rows.min()) * 4 - py),
        min(w, int(cols.max()) * 4 + 4 + px),
        min(h, int(rows.max()) * 4 + 4 + py),
    )
    share = (box[2] - box[0]) * (box[3] - box[1]) / (w * h)
    big_enough = min(box[2] - box[0], box[3] - box[1]) >= images.MIN_SIDE
    return box if big_enough and 0.15 <= share <= 0.9 else None


def frame_hashes(crops: list[Image.Image]) -> list[dict]:
    """Filtered pHash/dHash of frames, skipping repeats of an already kept frame."""
    kept, out = [], []
    for n, im in enumerate(crops):
        vh = images.visual_hash(im)
        if not vh:
            continue
        ph = int(vh.phash, 16)
        if any((ph ^ k).bit_count() <= FRAME_DUP_BITS for k in kept):
            continue
        kept.append(ph)
        out.append(dict(frame=n, phash=vh.phash, dhash=vh.dhash))
    return out


def _merge_line(segments: list[str], seen: set[str], line: str) -> None:
    """Append an OCR line unless it was seen before or repeats one of the last few (then keep the longer reading)."""
    low = line.lower()
    if low in seen:
        return
    seen.add(low)
    for i in range(len(segments) - 1, max(-1, len(segments) - 8), -1):
        prev = segments[i].lower()
        if low in prev or prev in low or difflib.SequenceMatcher(None, prev, low).ratio() > 0.75:
            if len(line) > len(segments[i]):
                segments[i] = line
            return
    segments.append(line)


def _changed_frames(fr: list[Image.Image]) -> list[Image.Image]:
    """Frames that differ from the previous kept one, thinned evenly to MAX_OCR_FRAMES."""
    picked, last = [], None
    for im in fr:
        dh = imagehash.dhash(im, 16)
        if last is None or dh - last > OCR_CHANGE_BITS:
            picked.append(im)
            last = dh
    if len(picked) > MAX_OCR_FRAMES:
        picked = [picked[round(i * (len(picked) - 1) / (MAX_OCR_FRAMES - 1))] for i in range(MAX_OCR_FRAMES)]
    return picked


def _ocr_frame(im: Image.Image) -> list[ocr.Line]:
    scale = max(1, -(-1000 // im.width))
    big = im.resize((im.width * scale, im.height * scale), Image.LANCZOS) if scale > 1 else im
    return ocr.run_tesseract(big, psm=11)


def onscreen_lines(fr: list[Image.Image]) -> tuple[list[ocr.Line], int]:
    """OCR lines of the changed frames, in frame order, and the number of frames read."""
    picked = _changed_frames(fr)
    with ThreadPoolExecutor(OCR_WORKERS) as pool:
        per_frame = list(pool.map(_ocr_frame, picked))
    return [ln for lines in per_frame for ln in lines], len(picked)


def transcript(lines: list[ocr.Line]) -> list[str]:
    """Readable on-screen text with repeated captions collapsed."""
    segments, seen = [], set()
    for text in ocr.readable_text(lines):
        _merge_line(segments, seen, text)
    return segments


def video_provenance(path: str, tags: dict) -> dict:
    """C2PA generators and editor names from container tags and the first/last 4 MB of the file."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(4 << 20)
        fh.seek(max(0, size - (4 << 20)))
        tail = fh.read()
    raw = head + tail
    software = {m.decode("utf-8", "replace") for m in EDITORS.findall(raw)}
    for k, v in tags.items():
        if re.search(r"(software|encoder|comment)$", k, re.I) and EDITORS.search(str(v).encode()):
            software.add(str(v)[:60])
    return dict(c2pa=sorted(images.c2pa_generators(raw)), software=sorted(software), ai=images.has_ai_source_type(raw))


def analyse(path: str) -> dict:
    """Uncached analysis of one video file (see module docstring)."""
    meta = probe(path)
    duration = float((meta.get("format") or {}).get("duration") or 0)
    tags = _tags(meta)
    vstreams = [s for s in meta.get("streams") or [] if s.get("codec_type") == "video"]
    fr = frames(path, duration)
    box = ad_region(fr)
    full = [Image.fromarray(f) for f in fr]
    crops = [im.crop(box) for im in full] if box else full
    lines, n_read = onscreen_lines(full) if ocr.available() else ([], 0)
    h, w = fr[0].shape if fr else (0, 0)
    return dict(
        duration=round(duration, 2),
        n_frames=len(fr),
        region=box,
        stream=dict(
            codec=vstreams[0].get("codec_name"), width=vstreams[0].get("width"), height=vstreams[0].get("height")
        )
        if vstreams
        else None,
        creation_time=tags.get("creation_time"),
        frame_hashes=frame_hashes(crops),
        ocr_frames=n_read,
        ocr=ocr.lines_to_json(lines, h, h > 1.5 * w),
        provenance=video_provenance(path, tags),
    )
