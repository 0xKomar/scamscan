"""Extract one feature record per item from a folder of scam-ad materials.

  python -m ftf.extract --data ROOT --out FEATURES_DIR [--no-video] [--jobs N]

Writes FEATURES_DIR/<item id with / as __>.json (the shape ftf.graph.load_items
reads), FEATURES_DIR/coverage.md, and FEATURES_DIR/_run/har_routing.json. Media
analyses are cached in FEATURES_DIR/_cache/. The data root is only read: nothing
in it is executed, rendered or modified, and no network request is made. Every file is first
typed by its content and scanned statically (ftf.extractor.safety); programs, archives, documents,
oversized files and files whose extension lies are kept away from the parsers and decoders. Visitor IPs,
sessions and click tokens found in the data are stored only as hashes.
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import json
import logging
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote_to_bytes, urlparse

from ftf.extractor import assets as assets_mod
from ftf.extractor import coverage, kit, media, safety
from ftf.extractor.common import Record, norm_asset_name
from ftf.extractor.har import Har, har_features, main_document, parse_har
from ftf.extractor.items import Item, discover, file_kind
from ftf.extractor.page import page_features, parse_html
from ftf.extractor.urls import url_features

log = logging.getLogger(__name__)


class Context:
    def __init__(self, data: str, out: str, run_video: bool):
        self.data, self.out, self.run_video = os.path.abspath(data), os.path.abspath(out), run_video
        self.cache = os.path.join(self.out, "_cache")

    def rel(self, path: str) -> str:
        return os.path.relpath(path, self.data)


# ---------------------------------------------------------------- HAR loading and routing


def page_hosts(item: Item) -> set[str]:
    """Hosts the item's own page files say they came from (save comment, capture manifest, MHTML header)."""
    hosts = set()
    for path in item.html + item.mhtml:
        try:
            with open(path, "rb") as fh:
                head = fh.read(4000).decode("utf-8", "replace")
        except OSError:
            continue
        m = re.search(r"<!-- saved from url=\(\d+\)(https?://\S+)|Snapshot-Content-Location:\s*(https?://\S+)", head)
        if m:
            hosts.add(urlparse(m.group(1) or m.group(2)).netloc.lower())
    if item.manifest:
        try:
            with open(item.manifest, encoding="utf-8") as fh:
                hosts.add(urlparse(json.load(fh).get("page_url") or "").netloc.lower())
        except (OSError, ValueError):
            pass
    return hosts - {""}


def load_hars(items: list[Item], ctx: Context) -> tuple[dict[str, list[Har]], dict[str, list[str]]]:
    hars, errors = {it.id: [] for it in items}, {it.id: [] for it in items}
    for it in items:
        for path in it.har:
            if os.path.getsize(path) > safety.MAX_FILE_BYTES_DEFAULT:
                errors[it.id].append(f"har {ctx.rel(path)}: too large, not parsed")
                continue
            try:
                hars[it.id].append(parse_har(path, ctx.rel(path), it.id))
            except Exception as exc:
                errors[it.id].append(f"har {ctx.rel(path)}: {type(exc).__name__}: {str(exc)[:160]}")
    return hars, errors


def route_hars(items: list[Item], hars: dict[str, list[Har]]) -> list[dict]:
    """Move a HAR to another item when none of its documents is on the filed item's page host
    and exactly one other item's page is on that host. Returns the routing log."""
    known = {it.id: page_hosts(it) for it in items}
    log = []
    for src in list(hars):
        for har in list(hars[src]):
            target = src
            if har.doc_hosts and not har.replay and known[src] and not (har.doc_hosts & known[src]):
                cands = [i for i, hosts in known.items() if i != src and har.doc_hosts & hosts]
                if len(cands) == 1:
                    target = cands[0]
            if target != src:
                har.routed = True
                hars[src].remove(har)
                hars[target].append(har)
            log.append(
                dict(har=har.rel, filed_under=src, page_host=urlparse(har.page_url or "").netloc, assigned_to=target)
            )
    return log


# ---------------------------------------------------------------- one item


def _read(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def load_pages(rec: Record, item: Item, hars: list[Har], ctx: Context, page_urls: list[str]):
    """Parsed pages (saved HTML, capture dom.html, MHTML; else the HAR's main document) and MHTML parts.
    Only real HTML files are listed under sources["html"] (graph.enrich_generic re-reads them)."""
    pages, parts = [], []
    for path in item.html:
        try:
            pages.append(parse_html(_read(path), ctx.rel(path)))
            rec.source("html", ctx.rel(path))
        except Exception as exc:
            rec.error("html", ctx.rel(path), exc)
    for path in item.mhtml:
        try:
            url, html, mparts = assets_mod.mhtml_parts(_read(path))
            rec.source("mhtml", ctx.rel(path))
            if url:
                page_urls.append(url)
            if html:
                pages.append(parse_html(html, ctx.rel(path)))
            parts += mparts
        except Exception as exc:
            rec.error("mhtml", ctx.rel(path), exc)
    if not pages:
        for har in hars:
            doc = main_document(har)
            if doc:
                pages.append(parse_html(doc[1], har.rel + "#document"))
                rec.info["notes"].append(f"page HTML taken from the main document in {har.rel}")
                break
    return pages, parts


def manifest_features(rec: Record, item: Item, ctx: Context, page_urls: list[str]) -> None:
    """page-capture manifest: page URL, capture time, capture tool and user agent."""
    with open(item.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    rec.source("manifest", ctx.rel(item.manifest))
    if man.get("page_url"):
        page_urls.append(man["page_url"])
    rec.timestamp("manifest.captured_at", man.get("captured_at"))
    rec.info["collector"]["capture_user_agent"] = man.get("user_agent")
    rec.info["collector"]["capture_tool"] = man.get("tool")


def asset_videos(item: Item) -> list[str]:
    out = []
    for d in item.asset_dirs:
        for dp, dn, fn in os.walk(d):
            dn.sort()
            out += [os.path.join(dp, f) for f in sorted(fn) if file_kind(f) == "video"]
    return out


def icon_names(pages) -> set[str]:
    """Normalised file names of the icons the pages declare (<link rel=icon>), to recognise them among the assets."""
    return {norm_asset_name(h) for p in pages for h in p.icons if not h.startswith("data:")} - {"", "index"}


def inline_icons(rec: Record, pages) -> None:
    """Icons embedded in the page as data: URIs (base64 or URL-encoded)."""
    for p in pages:
        for h in p.icons:
            m = re.match(r"data:[^,;]*(;base64)?,(.*)", h, re.S)
            if not m:
                continue
            try:
                body = base64.b64decode(m.group(2)) if m.group(1) else unquote_to_bytes(m.group(2))
            except ValueError:
                continue
            if len(body) >= 32:
                assets_mod.favicon(rec, body)


def identities(rec: Record, item: Item, files: list, loose_videos: list[str], ctx: Context) -> None:
    """Faces and logos from the reference base (ftf.extractor.identify) in screenshots, page images
    and sampled video frames (videos only without --no-video). No-op without OpenCV contrib or base."""
    from ftf.extractor import identify

    targets = [(p, None) for p in item.media if file_kind(os.path.basename(p)) == "image"]
    targets += media.page_image_candidates([a for a in files if a.origin == "files"])
    if not identify.available():
        return
    for path, digest in targets:
        try:
            identify.image_identities(rec, path, ctx.rel(path), ctx.cache, digest)
        except Exception as exc:
            rec.error("identify", ctx.rel(path), exc)
    if ctx.run_video:
        # HLS segments (.ts) are skipped: each is a few seconds of a video already sampled elsewhere or not at all
        for path in loose_videos + [p for p in asset_videos(item) if not p.lower().endswith(".ts")]:
            try:
                identify.video_identities(rec, path, ctx.rel(path), ctx.cache)
            except Exception as exc:
                rec.error("identify", ctx.rel(path), exc)


PREFETCH_WORKERS = 4  # analyses of one item run in parallel (see prefetch)


def prefetch_videos(pool: ThreadPoolExecutor, item: Item, ctx: Context) -> list:
    """Start the cached analyses of the item's videos (single files; HLS playlists stay in the main pass)."""
    if not ctx.run_video:
        return []
    loose = [p for p in item.media if file_kind(os.path.basename(p)) == "video"]
    return [
        pool.submit(media.warm_video, label, ctx.cache, kind)
        for videos, kind in ((loose, "video"), (asset_videos(item), "page_video"))
        for label, parts in media.group_playlists(videos)
        if len(parts) == 1 and parts[0] == label
    ]


def prefetch_images(pool: ThreadPoolExecutor, item: Item, files: list, ctx: Context) -> list:
    """Start the cached analyses of screenshots and page images (OCR, faces and logos)."""
    from ftf.extractor import identify

    shots = [p for p in item.media if file_kind(os.path.basename(p)) == "image"]
    cands = media.page_image_candidates([a for a in files if a.origin == "files"])
    futs = [pool.submit(media.warm_screenshot, p, ctx.cache) for p in shots]
    futs += [pool.submit(media.warm_page_image, p, d, ctx.cache) for p, d in cands]
    futs += [pool.submit(identify.warm_image, p, ctx.cache, d) for p, d in [(p, None) for p in shots] + cands]
    return futs


def extract_item(item: Item, hars: list[Har], har_errors: list[str], ctx: Context) -> dict:
    """One feature record. The slow per-file analyses are first computed into the cache in parallel
    (prefetch_*; errors there are ignored), then the record is built in a fixed order from the cache."""
    intake = safety.scan_item(item, ctx.rel)
    item = without_blocked(item, intake.blocked)
    with ThreadPoolExecutor(PREFETCH_WORKERS) as pool:
        warming = prefetch_videos(pool, item, ctx)
        return _extract_item(item, hars, har_errors, ctx, pool, warming, intake)


def without_blocked(item: Item, blocked: set[str]) -> Item:
    """A copy of the item without the files the safety scan kept from the parsers and decoders."""
    if not blocked:
        return item
    keep = lambda paths: [p for p in paths if p not in blocked]  # noqa: E731
    return dataclasses.replace(
        item,
        html=keep(item.html),
        mhtml=keep(item.mhtml),
        har=keep(item.har),
        media=keep(item.media),
        info=keep(item.info),
        manifest=None if item.manifest in blocked else item.manifest,
    )


def _extract_item(
    item: Item, hars: list[Har], har_errors: list[str], ctx: Context, pool, warming: list, intake: safety.Intake
) -> dict:
    rec = Record(item.id, item.parent)
    rec.info["notes"] += item.notes
    rec.info["errors"] += har_errors
    page_urls: list[str] = []
    pages, mhtml_parts = load_pages(rec, item, hars, ctx, page_urls)
    for p in pages:
        page_features(rec, p, page_urls)
    safety.scan_pages(intake, pages)
    if item.manifest:
        try:
            manifest_features(rec, item, ctx, page_urls)
        except Exception as exc:
            rec.error("manifest", ctx.rel(item.manifest), exc)
    for har in hars:
        try:
            har_features(rec, har, page_urls)
        except Exception as exc:
            rec.error("har features", har.rel, exc)
        try:
            kit.har_kit_features(rec, har.requests, page_urls)
        except Exception as exc:
            rec.error("kit har", har.rel, exc)
    files: list[assets_mod.Asset] = []
    try:
        files = [a for d in item.asset_dirs for a in assets_mod.files_in(d, "files") if a.path not in intake.blocked]
        files += mhtml_parts
        files += [
            assets_mod.Asset(urlparse(b["url"]).path.rsplit("/", 1)[-1] or "index", b["body"], b["host"], "har", None)
            for h in hars
            for b in h.bodies
            if b["rtype"] != "document"
        ]
        safety.scan_assets(intake, files)
        css, js = assets_mod.asset_features(rec, files, ctx.rel, icon_names(pages))
        kit.js_kit_features(rec, js, page_urls, assets_mod.disguised_js(files))
        for a in files:
            if a.url:
                kit.url_kit_features(rec, a.url)
        inline_icons(rec, pages)
        rec.info["fuzzy"] = assets_mod.fuzzy_hashes(pages[0].txt if pages else None, css, js)
    except Exception as exc:
        rec.error("assets", item.id, exc)
    try:
        warming += prefetch_images(pool, item, files, ctx)
    except Exception as exc:  # only a speed-up: the main pass below computes and reports
        log.debug("prefetch_failed item=%s error=%s", item.id, exc)
    for f in warming:
        f.exception()  # wait; a failed analysis is redone (and its error recorded) by the main pass
    try:
        media.page_image_features(rec, [a for a in files if a.origin == "files"], ctx.cache, ctx.rel)
    except Exception as exc:
        rec.error("page images", item.id, exc)
    for path in item.media:
        if file_kind(os.path.basename(path)) == "image":
            try:
                media.screenshot_features(rec, path, ctx.rel(path), ctx.cache, page_urls)
            except Exception as exc:
                rec.error("image", ctx.rel(path), exc)
    loose_videos = [p for p in item.media if file_kind(os.path.basename(p)) == "video"]
    for videos, kind in ((loose_videos, "video"), (asset_videos(item), "page_video")):
        for label, parts in media.group_playlists(videos):
            try:
                if len(parts) == 1 and parts[0] == label:
                    media.video_features(rec, label, ctx.rel(label), ctx.cache, page_urls, ctx.run_video, kind=kind)
                else:
                    media.playlist_features(rec, label, parts, ctx.rel, ctx.cache, page_urls, ctx.run_video, kind=kind)
            except Exception as exc:
                rec.error(kind.replace("_", " "), ctx.rel(label), exc)
    try:
        identities(rec, item, files, loose_videos, ctx)
    except Exception as exc:
        rec.error("identify", item.id, exc)
    for path in item.info:
        try:
            media.ytdlp_features(rec, path, ctx.rel(path))
        except Exception as exc:
            rec.error("info.json", ctx.rel(path), exc)
    url_features(rec, page_urls)
    kit.drop_first_party_sinks(rec, page_urls)
    intake.apply(rec)
    return rec.to_json()


# ---------------------------------------------------------------- output


def record_filename(item_id: str) -> str:
    return re.sub(r"[^\w.\-]", "_", item_id.replace("/", "__")) + ".json"


def remove_stale_records(out: str) -> int:
    """Delete earlier extractor records (top-level JSON with id + features) so removed items disappear."""
    n = 0
    for name in os.listdir(out):
        path = os.path.join(out, name)
        if not name.endswith(".json") or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and "id" in rec and "features" in rec:
            os.remove(path)
            n += 1
    return n


def write_json(path: str, obj) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, default=sorted)


def default_jobs() -> int:
    """Items processed in parallel when not given: one per CPU, at most 8 (the decoders and tesseract
    run as subprocesses, OpenCV releases the GIL)."""
    return max(1, min(8, os.cpu_count() or 2))


def _work_estimate(item: Item) -> int:
    """Bytes of the item's media (videos dominate the extraction time); only for ordering the work."""
    return sum(os.path.getsize(p) for p in item.media + asset_videos(item) if os.path.isfile(p))


def run(ctx: Context, jobs: int = 0) -> list[dict]:
    os.makedirs(os.path.join(ctx.out, "_run"), exist_ok=True)
    items = discover(ctx.data)
    hars, har_errors = load_hars(items, ctx)
    routing = route_hars(items, hars)
    remove_stale_records(ctx.out)

    def one(item: Item) -> dict:
        t0 = time.time()
        try:
            rec = extract_item(item, hars[item.id], har_errors[item.id], ctx)
        except Exception as exc:  # last resort: still write a record that says what failed
            rec = Record(item.id, item.parent).to_json()
            rec["errors"].append(f"item: {type(exc).__name__}: {str(exc)[:160]}")
        write_json(os.path.join(ctx.out, record_filename(item.id)), rec)
        print(
            f"{item.id}: {len(rec['features'])} feature types, {len(rec['errors'])} errors, {time.time() - t0:.1f}s",
            flush=True,
        )
        return rec

    # the slowest items (videos, many images) start first so the run does not end on one long item;
    # records keep the discovery order
    with ThreadPoolExecutor(jobs if jobs > 0 else default_jobs()) as pool:
        futures = {it.id: pool.submit(one, it) for it in sorted(items, key=lambda it: -_work_estimate(it))}
        records = [futures[it.id].result() for it in items]
    write_json(os.path.join(ctx.out, "_run", "har_routing.json"), routing)
    coverage.write(records, routing, ctx.out)
    return records


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="ftf.extract", description=__doc__.split("\n\n")[0])
    p.add_argument("--data", required=True, help="root folder of the materials (read only)")
    p.add_argument("--out", required=True, help="features directory to write")
    p.add_argument("--no-video", action="store_true", help="skip video decoding (hash + file name only)")
    p.add_argument("--jobs", type=int, default=0, help="items processed in parallel (default: CPUs, at most 8)")
    args = p.parse_args(argv)
    if not os.path.isdir(args.data):
        sys.exit(f"--data: not a directory: {args.data}")
    data_abs, out_abs = os.path.realpath(args.data), os.path.realpath(args.out)
    if out_abs == data_abs or out_abs.startswith(data_abs + os.sep):
        sys.exit("--out must not be inside --data (the data root is read only)")
    from ftf.extractor import missing_tools

    for tool, what in missing_tools().items():
        print(f"WARNING: {tool} not found on PATH, skipped: {what}", file=sys.stderr)
    t0 = time.time()
    records = run(Context(args.data, args.out, not args.no_video), args.jobs)
    print(f"{len(records)} items in {time.time() - t0:.1f}s -> {args.out}")


if __name__ == "__main__":
    main()
