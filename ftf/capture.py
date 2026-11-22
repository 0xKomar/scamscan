"""Open a URL in headless Chromium and save it as an ordinary page material.

  python -I -m ftf.capture URL OUT_DIR [--timeout 25]

OUT_DIR receives what an analyst would save by hand, so the normal extractor reads it unchanged:
  page.html        the rendered DOM, with Chrome's `<!-- saved from url=(N)URL -->` comment (final URL)
  page.har         every request and response, bodies embedded (kit, trackers, backends, redirects)
  screenshot.png   the first screen (1280x1800), for OCR and image hashes
  capture.json     requested URL, final URL, redirect chain, status, timings, what was blocked

Safety (the page is assumed hostile):
  - only http/https; hosts that resolve to loopback, private, link-local or reserved addresses are
    refused, and every request the page makes is checked the same way (no reaching the API itself,
    the LAN or cloud metadata);
  - downloads are refused, service workers blocked, no permissions granted, a fresh profile per call;
  - video and audio requests are aborted (size); the HAR is dropped if it exceeds MAX_HAR_BYTES;
  - one hard time limit for the whole capture.
"""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import re
import socket
import sys
import time
from urllib.parse import urlparse

GENERIC_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_HAR_BYTES = 60 * 1024 * 1024


class CaptureError(Exception):
    pass


def _public_host(host: str) -> bool:
    """True when every address the host resolves to is a public unicast address."""
    host = (host or "").strip("[]").lower()
    if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return True  # unresolvable: the browser will fail on its own, nothing private is reached
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            return False
    return True


def check_url(url: str) -> str:
    """Normalise a pasted URL and refuse what must not be opened. Returns the URL to open."""
    s = url.strip()
    if "://" not in s:
        if re.match(r"^[A-Za-z][\w+.-]*:(?!\d)", s):  # a scheme without '//' (javascript:, data:, mailto:)
            raise CaptureError(f"scheme not allowed: {s.split(':', 1)[0]}")
        s = "https://" + s
    u = urlparse(s)
    if u.scheme not in ("http", "https"):
        raise CaptureError(f"scheme not allowed: {u.scheme}")
    if not u.hostname:
        raise CaptureError("no host in URL")
    if not _public_host(u.hostname):
        raise CaptureError(f"host is not a public address: {u.hostname}")
    return s


def capture(url: str, out_dir: str, timeout: float = 25.0) -> dict:
    """Save the page at `url` into `out_dir` (created). Raises CaptureError when nothing was saved."""
    from playwright.sync_api import Error as PwError
    from playwright.sync_api import sync_playwright

    start = check_url(url)
    os.makedirs(out_dir, exist_ok=True)
    har_path = os.path.join(out_dir, "page.har")
    info: dict = {"requested": url, "opened": start, "blocked": [], "aborted_media": 0, "errors": []}
    allowed: dict[str, bool] = {}
    t0 = time.monotonic()

    def route(r):
        req = r.request
        host = urlparse(req.url).hostname or ""
        if req.url.startswith(("data:", "blob:")):
            return r.continue_()
        if urlparse(req.url).scheme not in ("http", "https"):
            info["blocked"].append(req.url[:200])
            return r.abort()
        if host not in allowed:
            allowed[host] = _public_host(host)
        if not allowed[host]:
            info["blocked"].append(req.url[:200])
            return r.abort()
        if req.resource_type == "media":
            info["aborted_media"] += 1
            return r.abort()
        return r.continue_()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(
                locale="pl-PL",
                user_agent=GENERIC_UA,
                viewport={"width": 1280, "height": 1800},
                accept_downloads=False,
                service_workers="block",
                record_har_path=har_path,
                record_har_content="embed",
            )
            ctx.route("**/*", route)
            page = ctx.new_page()
            page.set_default_timeout(timeout * 1000)
            status = None
            try:
                resp = page.goto(start, wait_until="domcontentloaded", timeout=timeout * 1000)
                status = resp.status if resp else None
                with contextlib.suppress(PwError):  # let scripts and lazy images settle, within the overall limit
                    page.wait_for_load_state(
                        "networkidle", timeout=max(1.0, min(8.0, timeout - (time.monotonic() - t0))) * 1000
                    )
            except PwError as e:
                info["errors"].append(f"navigation: {str(e).splitlines()[0][:200]}")
            final = page.url
            html = ""
            for _ in range(3):  # a client-side redirect can still be navigating
                try:
                    html = page.content()
                    break
                except PwError:
                    time.sleep(1)
            if html and final.startswith(("http://", "https://")):
                with open(os.path.join(out_dir, "page.html"), "w", encoding="utf-8") as fh:
                    fh.write(f"<!-- saved from url=({len(final):04d}){final} -->\n" + html)
            try:
                page.screenshot(path=os.path.join(out_dir, "screenshot.png"), full_page=False, timeout=10000)
            except PwError as e:
                info["errors"].append(f"screenshot: {str(e).splitlines()[0][:200]}")
            info.update(final=final, status=status, title=_safe(page.title))
            ctx.close()  # writes the HAR
        finally:
            browser.close()
    if os.path.exists(har_path) and os.path.getsize(har_path) > MAX_HAR_BYTES:
        os.remove(har_path)
        info["errors"].append("HAR larger than limit, dropped")
    if os.path.exists(har_path):
        info["redirects"] = _redirects(har_path)
    info["seconds"] = round(time.monotonic() - t0, 1)
    saved = [f for f in ("page.html", "page.har", "screenshot.png") if os.path.exists(os.path.join(out_dir, f))]
    info["saved"] = saved
    with open(os.path.join(out_dir, "capture.json"), "w", encoding="utf-8") as fh:
        json.dump(info, fh, ensure_ascii=False, indent=1)
    if not saved:
        raise CaptureError("; ".join(info["errors"]) or "nothing saved")
    return info


def _safe(fn) -> str:
    try:
        return fn()[:300]
    except Exception:  # noqa: BLE001 - a title is optional
        return ""


def _redirects(har_path: str) -> list[str]:
    """The main document's redirect chain, from the HAR (3xx responses with a Location)."""
    try:
        with open(har_path, encoding="utf-8") as fh:
            entries = json.load(fh)["log"]["entries"]
    except (OSError, ValueError, KeyError):
        return []
    out = [
        f"{e['request']['url'][:200]} -> {e['response']['redirectURL'][:200]}"
        for e in entries
        if 300 <= e["response"]["status"] < 400 and e["response"].get("redirectURL")
    ]
    return out[:20]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("out_dir")
    ap.add_argument("--timeout", type=float, default=25.0)
    a = ap.parse_args(argv)
    try:
        info = capture(a.url, a.out_dir, a.timeout)
    except CaptureError as e:
        sys.exit(f"capture failed: {e}")
    print(
        json.dumps(
            {k: info.get(k) for k in ("final", "status", "title", "saved", "seconds", "errors")}, ensure_ascii=False
        )
    )


if __name__ == "__main__":
    main()
