"""Keyword search in the public Meta Ad Library web UI, without login.

How it works
------------
The Ad Library search page (facebook.com/ads/library/?q=...&country=PL...) is
loaded in a headless Chromium (Playwright, Apache-2.0). The page itself does
the work: it renders the first ~10 results from JSON embedded in the HTML
(``ad_library_main.search_results_connection``) and fetches more, 10 at a time,
with a GraphQL POST (``AdLibrarySearchPaginationQuery``) when the result grid
is scrolled. We only *read* those two payloads: the embedded JSON is parsed out
of the HTML, the GraphQL responses are captured from the network, and the page
is scrolled until enough ads came back. Nothing is replayed or forged, so a
changed ``doc_id`` or token scheme on Meta's side does not break us.

Each result node carries: ``ad_archive_id`` (library id), ``collation_id`` and
``collation_count`` ("this ad has multiple versions"), ``page_id``/``page_name``,
``start_date``/``end_date`` (epoch), ``publisher_platform``, ``is_active``,
categories, finserv flags, and a ``snapshot`` with the creative: body text,
title, link description, caption (the display domain shown under the creative),
``link_url`` (landing URL), CTA text/type, ``display_format`` (IMAGE, VIDEO,
DCO, CAROUSEL ...), ``images`` / ``videos`` / ``cards`` with fbcdn media URLs,
page like count, page categories and profile URL.

What was tried and failed (2026-11-21)
--------------------------------------
- Plain HTTP GET of the search URL: HTTP 403 with a JavaScript challenge page
  (``/__rd_verify_...``). We do not solve that challenge outside a browser.
- Official Ad Library API (``ads_archive``): needs an identity-verified
  developer token; it returns no landing URL and no media. Not used.

How it breaks
-------------
- Login wall or checkpoint redirect, ``xfb_ad_library_is_captcha_required:true``,
  HTTP 429, or GraphQL ``errors`` (rate limit): ``BlockedError`` is raised and the run
  stops; the caller must not retry quickly.
- Renamed JSON keys (``search_results_connection``, ``collated_results``,
  ``snapshot``): no ads are parsed; ``search`` reports 0 results with a warning
  for every query, which is the signal to re-inspect a saved raw payload.
- fbcdn media URLs are signed and expire after some days: download media in the
  same run (to_records does).

Terms of service: automated collection from the Ad Library web UI conflicts with
Meta's terms (the API is the sanctioned route). Volume is kept small (one page
load per keyword, a few scrolls, pauses of several seconds); no account, no
cookies kept between runs, only the search terms are sent.

All responses are untrusted data: they are parsed as JSON, never executed, and
saved raw under the run directory for audit.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import random
import re
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, urlencode, urlparse

BASE = "https://www.facebook.com/ads/library/"
GENERIC_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
SCRIPT_JSON = re.compile(r'<script type="application/json"[^>]*>(.*?)</script>', re.S)


class BlockedError(RuntimeError):
    """Login wall, captcha, rate limit or challenge that did not clear: stop the run."""


Blocked = BlockedError  # backwards-compatible name


@dataclass
class Query:
    q: str
    country: str = "PL"
    active_status: str = "active"  # active | inactive | all
    start_min: str | None = None  # YYYY-MM-DD: ads that started running on/after this day
    start_max: str | None = None
    search_type: str = "keyword_unordered"  # or keyword_exact_phrase
    media_type: str = "all"
    page_id: str | None = None  # all ads of one advertiser page (search_type=page); q is then a label

    def url(self) -> str:
        params = [
            ("active_status", self.active_status),
            ("ad_type", "all"),
            ("country", self.country),
            ("is_targeted_country", "false"),
            ("media_type", self.media_type),
        ]
        if self.page_id:
            params += [("search_type", "page"), ("view_all_page_id", self.page_id)]
        else:
            params += [("q", self.q), ("search_type", self.search_type)]
        if self.start_min or self.start_max:
            params += [("start_date[min]", self.start_min or ""), ("start_date[max]", self.start_max or "")]
        return BASE + "?" + urlencode(params, quote_via=quote)


@dataclass
class QueryResult:
    query: Query
    ads: list[dict] = field(default_factory=list)
    total_reported: int | None = None  # "~N results" count from the page
    pages: int = 0
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- parsing (pure functions)


def _walk(obj, key: str):
    """Yield every value stored under `key` anywhere in a nested JSON object."""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k == key:
                    yield v
                elif isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)


def json_docs(text: str) -> list:
    """Parse a GraphQL body (one or more JSON documents, one per line, maybe 'for (;;);'-prefixed)."""
    text = text.removeprefix("for (;;);")
    docs = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            with contextlib.suppress(json.JSONDecodeError):
                docs.append(json.loads(line))
    return docs


def connections(doc) -> list[dict]:
    return [c for c in _walk(doc, "search_results_connection") if isinstance(c, dict)]


def html_connections(html: str) -> list[dict]:
    out = []
    for blob in SCRIPT_JSON.findall(html):
        if "search_results_connection" not in blob:
            continue
        try:
            out += connections(json.loads(blob))
        except json.JSONDecodeError:
            continue
    return out


def _clean(s) -> str:
    s = (s or "").strip() if isinstance(s, str) else ""
    return "" if (not s or "{{" in s) else s  # DCO templates such as {{product.name}}


def unwrap_link(url: str | None) -> str | None:
    """l.facebook.com/l.php?u=<target> -> target. The URL is data only; it is never fetched here."""
    if not url:
        return None
    p = urlparse(url)
    if p.netloc.endswith("facebook.com") and p.path == "/l.php":
        return parse_qs(p.query).get("u", [url])[0]
    return url


def display_domain(caption: str | None) -> str | None:
    """'HTTP://WWW.ALPECIN.PL/' -> 'alpecin.pl'; captions that are not a host name return None."""
    c = _clean(caption).lower()
    c = re.sub(r"^https?://", "", c).split("/")[0].removeprefix("www.")
    return c if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", c or "") else None


def normalise_ad(node: dict) -> dict:
    """One flat ad record from a `collated_results` node."""
    s = node.get("snapshot") or {}
    cards = s.get("cards") or []
    texts, titles, descs, links, captions, ctas = [], [], [], [], [], []
    images, videos = [], []

    def take(obj):
        body = obj.get("body")
        texts.append(_clean(body.get("text") if isinstance(body, dict) else body))
        titles.append(_clean(obj.get("title")))
        descs.append(_clean(obj.get("link_description")))
        links.append(unwrap_link(obj.get("link_url")))
        captions.append(obj.get("caption"))
        ctas.append(_clean(obj.get("cta_text")))
        images.extend(im.get("original_image_url") or im.get("resized_image_url") for im in obj.get("images") or [])
        if obj.get("original_image_url") or obj.get("resized_image_url"):
            images.append(obj.get("original_image_url") or obj.get("resized_image_url"))
        videos.extend(
            dict(sd=v.get("video_sd_url"), hd=v.get("video_hd_url"), preview=v.get("video_preview_image_url"))
            for v in (obj.get("videos") or []) + ([obj] if obj.get("video_sd_url") or obj.get("video_hd_url") else [])
        )

    take(s)
    for c in cards:
        take(c)
    texts.extend(_clean(t.get("text") if isinstance(t, dict) else t) for t in s.get("extra_texts") or [])
    images.extend(im.get("original_image_url") or im.get("resized_image_url") for im in s.get("extra_images") or [])

    def uniq(xs):
        return list(dict.fromkeys(x for x in xs if x))

    domains = uniq(display_domain(c) for c in captions)
    regional = (node.get("regional_regulation_data") or {}).get("finserv") or {}

    def epoch(t):
        return dt.datetime.fromtimestamp(t, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None

    return dict(
        ad_archive_id=str(node.get("ad_archive_id")),
        collation_id=str(node.get("collation_id") or "") or None,
        versions=node.get("collation_count"),
        page_id=str(node.get("page_id") or s.get("page_id") or "") or None,
        page_name=node.get("page_name") or s.get("page_name"),
        page_profile_uri=s.get("page_profile_uri"),
        page_like_count=s.get("page_like_count"),
        page_categories=s.get("page_categories") or [],
        page_is_deleted=node.get("page_is_deleted"),
        is_active=node.get("is_active"),
        start_date=epoch(node.get("start_date")),
        end_date=epoch(node.get("end_date")),
        platforms=node.get("publisher_platform") or [],
        categories=node.get("categories") or [],
        display_format=s.get("display_format"),
        body=uniq(texts),
        titles=uniq(titles),
        link_descriptions=uniq(descs),
        display_domains=domains,
        captions=uniq(_clean(c) for c in captions),
        landing_urls=uniq(links),
        cta_text=_clean(s.get("cta_text")) or next((c for c in ctas if c), None),
        cta_type=s.get("cta_type"),
        image_urls=uniq(images),
        videos=[v for v in videos if v["sd"] or v["hd"] or v["preview"]],
        contains_digital_created_media=node.get("contains_digital_created_media"),
        finserv_deemed=regional.get("is_deemed_finserv"),
        byline=s.get("byline"),
        disclaimer=s.get("disclaimer_label"),
        library_url=f"https://www.facebook.com/ads/library/?id={node.get('ad_archive_id')}",
    )


def ads_from_connection(conn: dict) -> list[dict]:
    return [
        normalise_ad(node)
        for edge in conn.get("edges") or []
        for node in (edge.get("node") or {}).get("collated_results") or []
        if node.get("ad_archive_id")
    ]


# ---------------------------------------------------------------- browser driver


def _check_blocked(page, html: str | None = None) -> None:
    url = page.url
    if "/login" in url or "checkpoint" in url:
        raise BlockedError(f"login wall or checkpoint: {url[:120]}")
    if html and '"xfb_ad_library_is_captcha_required":true' in html:
        raise BlockedError("captcha required")


def search(
    queries: list[Query],
    max_per_query: int = 20,
    max_total: int = 300,
    pause: float = 5.0,
    raw_dir: str | None = None,
    headless: bool = True,
    log=print,
) -> list[QueryResult]:
    """Run each query in a fresh page of one browser context; return parsed ads per query.

    Sleeps `pause` (+ jitter) seconds between scrolls and queries. Stops everything on BlockedError.
    """
    from playwright.sync_api import sync_playwright

    results: list[QueryResult] = []
    seen_total: set[str] = set()
    if raw_dir:
        os.makedirs(raw_dir, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        ctx = browser.new_context(locale="pl-PL", user_agent=GENERIC_UA, viewport={"width": 1280, "height": 1800})
        try:
            for qn, query in enumerate(queries):
                if len(seen_total) >= max_total:
                    log(f"[meta_ads] max_total {max_total} reached; skipping remaining queries")
                    break
                res = QueryResult(query)
                results.append(res)
                captured: list[tuple[int, str]] = []
                errors: list[str] = []

                def on_response(r, captured=captured, errors=errors):
                    if "/api/graphql" not in r.url:
                        return
                    if r.status == 429:
                        errors.append("HTTP 429")
                        return
                    if "AdLibrarySearchPaginationQuery" not in (r.request.post_data or ""):
                        return
                    try:
                        captured.append((r.status, r.text()))
                    except Exception as exc:  # noqa: BLE001  Playwright raises varied errors when the body is gone; recorded in errors
                        errors.append(f"body: {exc}")

                page = ctx.new_page()
                page.on("response", on_response)
                try:
                    resp = page.goto(query.url(), wait_until="domcontentloaded", timeout=60000)
                    if resp is not None and resp.status == 429:
                        raise BlockedError("HTTP 429 on search page")
                    # the JS challenge (if any) reloads the page; wait for the result grid data
                    html, conns = "", []
                    for _ in range(10):
                        time.sleep(2)
                        try:
                            html = page.content()
                        except Exception as e:  # the JS challenge reloads the page mid-read; try again
                            if "navigating" not in str(e):
                                raise
                            continue
                        _check_blocked(page, html)
                        conns = html_connections(html)
                        if conns:
                            break
                    if not conns:
                        if "rd_verify" in html:
                            raise BlockedError("JavaScript challenge did not clear")
                        res.warnings.append("no embedded search results (layout change, or zero results)")
                    if raw_dir:
                        with open(os.path.join(raw_dir, f"q{qn:02d}_page.json"), "w", encoding="utf-8") as fh:
                            json.dump(conns, fh, ensure_ascii=False)
                    seen: dict[str, dict] = {}
                    has_next = False
                    for c in conns:
                        res.total_reported = res.total_reported or c.get("count")
                        has_next = bool((c.get("page_info") or {}).get("has_next_page"))
                        for ad in ads_from_connection(c):
                            seen.setdefault(ad["ad_archive_id"], ad)
                    res.pages = 1
                    stale = 0
                    while len(seen) < max_per_query and has_next and stale < 3:
                        n_before = len(captured)
                        page.mouse.wheel(0, 20000)
                        time.sleep(pause + random.uniform(0, pause / 2))
                        _check_blocked(page)
                        if errors and any("429" in e for e in errors):
                            raise BlockedError("HTTP 429 on GraphQL pagination")
                        if len(captured) == n_before:
                            stale += 1
                            continue
                        for _status, body in captured[n_before:]:
                            res.pages += 1
                            if raw_dir:
                                with open(
                                    os.path.join(raw_dir, f"q{qn:02d}_gql{res.pages:02d}.txt"), "w", encoding="utf-8"
                                ) as fh:
                                    fh.write(body)
                            for doc in json_docs(body):
                                if doc.get("errors"):
                                    msg = json.dumps(doc["errors"])[:300]
                                    if re.search(r"rate|limit|1675004|temporar", msg, re.I):
                                        raise BlockedError(f"GraphQL error: {msg}")
                                    res.warnings.append(f"graphql error: {msg}")
                                for c in connections(doc):
                                    has_next = bool((c.get("page_info") or {}).get("has_next_page"))
                                    for ad in ads_from_connection(c):
                                        seen.setdefault(ad["ad_archive_id"], ad)
                    room = max_total - len(seen_total)
                    for ad in list(seen.values())[: min(max_per_query, room)]:
                        ad["query"] = query.q
                        res.ads.append(ad)
                        seen_total.add(ad["ad_archive_id"])
                    log(
                        f"[meta_ads] {query.q!r}: {len(res.ads)} ads kept (page reports ~{res.total_reported}, "
                        f"{res.pages} payloads){' WARN ' + '; '.join(res.warnings) if res.warnings else ''}"
                    )
                finally:
                    page.close()
                if qn + 1 < len(queries):
                    time.sleep(pause + random.uniform(0, pause))
        finally:
            ctx.close()
            browser.close()
    return results


def default_window(days: int, today: dt.date | None = None) -> tuple[str, str]:
    today = today or dt.datetime.now().astimezone().date()
    return (today - dt.timedelta(days=days)).isoformat(), today.isoformat()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Search the Meta Ad Library (no login); print ads as JSON lines")
    ap.add_argument("keywords", nargs="+")
    ap.add_argument("--country", default="PL")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--status", default="active")
    ap.add_argument("--max-per-query", type=int, default=10)
    a = ap.parse_args()
    lo, hi = default_window(a.days)
    for r in search([Query(k, a.country, a.status, lo, hi) for k in a.keywords], a.max_per_query):
        for ad in r.ads:
            print(json.dumps(ad, ensure_ascii=False))
