"""Turn Ad Library ads (from meta_ads.search) into feature records for ftf.graph.

One record per ad, written to FEATURES_DIR/fb_<ad_archive_id>.json in the shape
ftf.graph.load_items reads. Creatives (images, video poster frames and videos)
are downloaded from Meta's CDN into RUN_DIR/media/ under content-hash names;
they are only decoded (Pillow, ffmpeg), never executed or opened in a browser.
Landing URLs are recorded as data only; they are never fetched.

Feature types written (see config/relations.toml for how each is scored):
  ad_library_id         library id, and "collation:<id>" (Meta's own "same creative and text" group)
  ad_library_page_id    advertiser page id
  ad_library_page_name  advertiser page name (case-folded)
  ad_display_domain     domain shown in the caption under the creative
  page_domain, page_reg_domain   host of the landing URL (platform hosts skipped)
  cta_text              call-to-action button text
  title, headline       ad headline(s) / link description
  person_name, price    from the ad text (same extractor helpers as for landing pages)
and visual_hashes [{kind, source, phash, dhash}] with the extractor's size/entropy
filter: "image" for still images and video poster frames, "video_frame" for
distinct frames of the video.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from ftf.discover.meta_ads import GENERIC_UA
from ftf.extractor import images, ocr, video
from ftf.extractor.common import is_public_host, reg_domain, sha256
from ftf.extractor.media import cached, normalise_name
from ftf.extractor.page import person_names, prices

MAX_VIDEO_BYTES = 20 << 20
MAX_IMAGE_BYTES = 15 << 20
MAX_FRAME_HASHES = 12
PLATFORM = re.compile(
    r"(^|\.)(facebook\.com|fb\.me|fb\.com|instagram\.com|messenger\.com|whatsapp\.com|wa\.me|"
    r"meta\.com|m\.me|apps\.apple\.com|play\.google\.com|bit\.ly)$"
)
ANALYSIS_VERSION = 1


# ---------------------------------------------------------------- media download (CDN only)


def _ext(body: bytes) -> str:
    if body[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if body[:4] == b"\x89PNG":
        return ".png"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return ".webp"
    if body[4:8] == b"ftyp":
        return ".mp4"
    if body[:4] == b"GIF8":
        return ".gif"
    return ".bin"


def download(url: str, media_dir: str, limit: int, pause: float = 0.5) -> str | None:
    """Fetch one fbcdn media URL into media_dir/<sha256[:20]><ext>; None on error, non-CDN host or oversize."""
    host = urlparse(url).netloc.lower()
    if not (host.endswith(".fbcdn.net") or host.endswith(".cdninstagram.com")):
        return None  # never follow anything that is not Meta's media CDN
    req = urllib.request.Request(url, headers={"User-Agent": GENERIC_UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read(limit + 1)
    except Exception:
        return None
    finally:
        time.sleep(pause + random.uniform(0, pause))
    if len(body) > limit or not body:
        return None
    path = os.path.join(media_dir, sha256(body)[:20] + _ext(body))
    if not os.path.exists(path):
        with open(path, "wb") as fh:
            fh.write(body)
    return path


# ---------------------------------------------------------------- analyses (cached per file content)


def analyse_image(path: str, run_ocr: bool) -> dict:
    with open(path, "rb") as fh:
        raw = fh.read()
    im = images.to_rgb(images.load_image(raw))
    vh = images.visual_hash(im)
    res = dict(size=list(im.size), phash=vh.phash if vh else None, dhash=vh.dhash if vh else None, ocr=[])
    if run_ocr and ocr.available():
        res["ocr"] = ocr.readable_text(ocr.run_tesseract(ocr.prepare_screenshot(im)))
    return res


def analyse_video(path: str) -> dict:
    meta = video.probe(path)
    duration = float((meta.get("format") or {}).get("duration") or 0)
    from PIL import Image

    fr = [Image.fromarray(f) for f in video.frames(path, duration)]
    return dict(duration=round(duration, 2), n_frames=len(fr), frame_hashes=video.frame_hashes(fr)[:MAX_FRAME_HASHES])


# ---------------------------------------------------------------- records


def _norm_host(url: str) -> str | None:
    try:
        host = urlparse(url if "://" in url else "http://" + url).netloc.lower().split(":")[0]
    except ValueError:
        return None
    host = host.removeprefix("www.")
    return host or None


def triage(ad: dict) -> list[str]:
    """Cheap textual red flags, for the operator's eyes only (not used by the engine)."""
    text = " ".join(ad["body"] + ad["titles"] + ad["link_descriptions"]).lower()
    flags = []
    if re.search(
        r"brzosk|inpost|morawieck|tusk|olejnik|lewandowsk|kwaśniewsk|duda|nawrock|orlen|pko|glapiński|"
        r"baltic pipe|elon musk",
        text,
    ) and re.search(
        r"inwestyc|zarab|dochód|zysk|platform\w* inwest|"
        r"zł dzienn|pasywn|kryptow|bitcoin",
        text,
    ):
        flags.append("celebrity/brand + investment lure")
    if re.search(r"(\d[\d .]*\s?(zł|pln|€|euro)).{0,40}(dzien|dzień|tydzień|miesiąc|tygodn)", text):
        flags.append("income promise")
    if re.search(r"prostat|stawy|stawów|odchudz|cukrzyc|nadciśnien|grzybic|potencj|łuszczyc", text) and re.search(
        r"lekarz|profesor|cudown|metod|naturaln|rewolucyjn|tylko dziś|-\d+ ?%", text
    ):
        flags.append("miracle-cure / supplement")
    if re.search(r"kasyn|casino|bonanza|darmow\w* spin|free spin|jackpot|slot|plinko|aviator", text):
        flags.append("gambling")
    land = {_norm_host(u) for u in ad["landing_urls"]} - {None}
    disp = set(ad["display_domains"])
    if land and disp and not ({reg_domain(h) for h in land} & {reg_domain(d) for d in disp}):
        flags.append("display domain != landing domain")
    if (ad.get("page_like_count") or 0) < 50:
        flags.append(f"page has {ad.get('page_like_count') or 0} likes")
    return flags


def creative_shingles(ocr_text: str, n: int = 4, limit: int = 300) -> list[str]:
    """Hashed word 4-grams of the text read from the creative (OCR), for the proposed `creative_text` family.

    Scam networks re-use one lure template across throwaway pages with re-worded captions; the
    words burned into the image stay the same. Stored hashed (h16) to keep records small.
    """
    from ftf.extractor.common import h16
    from ftf.extractor.ocr import fold

    words = re.findall(r"[a-z]{3,}", fold(ocr_text or ""))
    grams = dict.fromkeys(" ".join(words[k : k + n]) for k in range(len(words) - n + 1))
    return sorted({h16(g)[:12] for g in list(grams)[:limit]})


def build_record(ad: dict, media: list[dict], run: str, data_root: str) -> dict:
    feats: dict[str, set[str]] = {}

    def add(t, v):
        if v not in (None, "", "None"):
            feats.setdefault(t, set()).add(str(v))

    add("ad_library_id", ad["ad_archive_id"])
    if ad.get("collation_id"):
        add("ad_library_id", f"collation:{ad['collation_id']}")
    add("ad_library_page_id", ad.get("page_id"))
    if ad.get("page_name"):
        add("ad_library_page_name", normalise_name(ad["page_name"]))
    for d in ad["display_domains"]:
        if not PLATFORM.search(d):
            add("ad_display_domain", reg_domain(d))
    for u in ad["landing_urls"]:
        h = _norm_host(u)
        if h and not PLATFORM.search(h) and not is_public_host(h):
            add("page_domain", h)
            add("page_reg_domain", reg_domain(h))
    add("cta_text", ad.get("cta_text"))
    for t in ad["titles"]:
        if len(t) >= 8:
            add("title", t)
    for t in ad["link_descriptions"]:
        if len(t) >= 12:
            add("headline", t)
    body = "\n".join(ad["body"])
    for n in person_names(body):
        add("person_name", n)
    for p in prices(body):
        add("price", p)
    visual, ocr_text = [], []
    for m in media:
        rel = os.path.relpath(m["path"], data_root)
        res = m["analysis"]
        if m["kind"] in ("image", "poster") and res.get("phash"):
            visual.append(dict(kind="image", source=rel, phash=res["phash"], dhash=res["dhash"]))
            ocr_text += res.get("ocr", [])
        elif m["kind"] == "video":
            visual += [
                dict(kind="video_frame", source=f"{rel}#{f['frame']}", phash=f["phash"], dhash=f["dhash"])
                for f in res.get("frame_hashes", [])
            ]
    ocr_joined = "\n".join(dict.fromkeys(ocr_text))
    for g in creative_shingles(ocr_joined):
        add("ocr_shingle", g)
    now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    stamps = [["ad_library.start_date", ad["start_date"]]] if ad.get("start_date") else []
    stamps.append(["discover.seen", now])
    headline = ad["titles"][0] if ad["titles"] else None
    title = f"{ad.get('page_name') or '?'}: {headline or (ad['body'][0][:80] if ad['body'] else '')}"
    return dict(
        id=f"fb_{ad['ad_archive_id']}",
        parent=f"fb_{ad['ad_archive_id']}",
        sources=dict(ad_library=[ad["library_url"]], media=[os.path.relpath(m["path"], data_root) for m in media]),
        title=title[:200],
        headline=headline,
        text="\n".join(ad["body"] + ad["titles"] + ad["link_descriptions"])[:20000],
        timestamps=stamps,
        features={k: sorted(v) for k, v in sorted(feats.items())},
        visual_hashes=visual,
        ocr_text=ocr_joined[:5000],
        ad=ad,
        triage=triage(ad),
        discover=dict(run=run, query=ad.get("query"), first_seen=now, last_seen=now),
    )


def ad_media(ad: dict, media_dir: str, cache_dir: str, run_video: bool, run_ocr: bool) -> list[dict]:
    """Download and analyse the creative(s) of one ad: images, video posters, videos (first one only)."""
    out = []
    for url in ad["image_urls"][:6]:
        p = download(url, media_dir, MAX_IMAGE_BYTES)
        if p:
            out.append(dict(kind="image", path=p))
    for n, v in enumerate(ad["videos"][:3]):
        if v.get("preview"):
            p = download(v["preview"], media_dir, MAX_IMAGE_BYTES)
            if p:
                out.append(dict(kind="poster", path=p))
        if run_video and n == 0 and (v.get("sd") or v.get("hd")):
            p = download(v.get("sd") or v.get("hd"), media_dir, MAX_VIDEO_BYTES)
            if p:
                out.append(dict(kind="video", path=p))
    for m in out:
        digest = os.path.basename(m["path"]).split(".")[0]
        try:
            if m["kind"] == "video":
                m["analysis"] = cached(cache_dir, "advideo", digest, ANALYSIS_VERSION, lambda: analyse_video(m["path"]))
            else:
                m["analysis"] = cached(
                    cache_dir,
                    "adimage" + ("-ocr" if run_ocr else ""),
                    digest,
                    ANALYSIS_VERSION,
                    lambda: analyse_image(m["path"], run_ocr),
                )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            m["analysis"] = dict(error=f"{type(exc).__name__}: {exc}"[:200])
    return out


def write_records(
    ads: list[dict],
    features_dir: str,
    run_dir: str,
    data_root: str,
    run: str,
    run_video: bool = True,
    run_ocr: bool = True,
    jobs: int = 4,
    log=print,
) -> dict[str, str]:
    """Write one record per ad; returns {record id: 'new' | 'updated'}.

    An ad already recorded by an earlier run keeps its media, hashes and first_seen;
    only its library fields (active status, end date, versions) and last_seen are refreshed.
    """
    media_dir = os.path.join(run_dir, "media")
    cache_dir = os.path.join(data_root, "_cache")
    os.makedirs(media_dir, exist_ok=True)
    os.makedirs(features_dir, exist_ok=True)
    status: dict[str, str] = {}

    def one(ad: dict) -> tuple[str, str]:
        rid = f"fb_{ad['ad_archive_id']}"
        path = os.path.join(features_dir, rid + ".json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                old = json.load(fh)
            now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            old["ad"].update({k: ad[k] for k in ("is_active", "end_date", "versions", "page_like_count")})
            old["discover"]["last_seen"] = now
            if "ocr_shingle" not in old["features"] and old.get("ocr_text"):  # records from before v2
                old["features"]["ocr_shingle"] = creative_shingles(old["ocr_text"])
            rec, state = old, "updated"
        else:
            media = ad_media(ad, media_dir, cache_dir, run_video, run_ocr)
            rec, state = build_record(ad, media, run, data_root), "new"
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False, indent=1)
        os.replace(path + ".tmp", path)
        return rid, state

    with ThreadPoolExecutor(jobs) as pool:
        for n, (rid, state) in enumerate(pool.map(one, ads), 1):
            status[rid] = state
            if n % 25 == 0:
                log(f"[to_records] {n}/{len(ads)} records")
    return status
