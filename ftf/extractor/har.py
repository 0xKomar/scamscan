"""HAR parsing and HAR-derived features.

Relies on the HAR 1.2 fields that Chrome, Firefox and the page-capture tool all
write: log.entries[].request.url, response.status/headers/content, serverIPAddress,
startedDateTime, and Chrome's optional _resourceType. Missing fields are tolerated.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from ftf.extractor.common import STATIC_IMAGE_EXT, Record, is_public_host, is_shared_infra_ip, path_pattern, reg_domain


@dataclass
class HostStats:
    n: int = 0
    ips: set = field(default_factory=set)
    server: set = field(default_factory=set)
    paths: set = field(default_factory=set)


@dataclass
class Har:
    path: str
    rel: str
    filed_under: str
    creator: str | None
    page_url: str | None
    doc_hosts: set
    replay: bool  # recorded from a local file:// copy, not the live site
    started: str | None
    hosts: dict
    bodies: list  # dicts: url, host, mime, body (bytes), rtype
    routed: bool = False
    redirects: list = field(default_factory=list)  # (status, from_host, to_host) for 3xx responses
    requests: list = field(default_factory=list)  # (method, url) of every request, for kit.har_kit_features


def _is_document(entry: dict) -> bool:
    rtype = entry.get("_resourceType")
    if rtype:
        return rtype == "document"
    mime = ((entry.get("response") or {}).get("content") or {}).get("mimeType") or ""
    return "text/html" in mime


def _body(content: dict) -> bytes | None:
    text = content.get("text")
    if not text:
        return None
    if content.get("encoding") == "base64":
        return base64.b64decode(text)
    return text.encode("utf-8", "surrogatepass")


def parse_har(path: str, rel: str, filed_under: str) -> Har:
    with open(path, encoding="utf-8", errors="replace") as fh:
        log = json.load(fh).get("log") or {}
    entries = [e for e in log.get("entries") or [] if isinstance(e, dict) and e.get("request")]
    pages = log.get("pages") or []
    docs = [e["request"].get("url", "") for e in entries if _is_document(e)]
    live_docs = [u for u in docs if u.startswith("http")]
    page_url = live_docs[0] if live_docs else None
    title = str(pages[0].get("title", "")) if pages else ""
    if not page_url and title.startswith("http"):
        page_url = title
    hosts: dict[str, HostStats] = {}
    bodies = []
    redirects = []
    requests = []
    for e in entries:
        url = e["request"].get("url", "")
        requests.append((str(e["request"].get("method") or "GET"), url))
        u = urlparse(url)
        host = u.netloc.lower()
        if not host or host == "delivered":
            continue
        hs = hosts.setdefault(host, HostStats())
        hs.n += 1
        if e.get("serverIPAddress"):
            hs.ips.add(str(e["serverIPAddress"]).strip("[]"))
        resp = e.get("response") or {}
        for hd in resp.get("headers") or []:
            name = str(hd.get("name", "")).lower()
            if name in ("server", "x-powered-by", "via"):
                hs.server.add(f"{name}={hd.get('value')}")
        status = resp.get("status") or 0
        target = resp.get("redirectURL") or next(
            (
                str(hd.get("value", ""))
                for hd in resp.get("headers") or []
                if str(hd.get("name", "")).lower() == "location"
            ),
            "",
        )
        if 300 <= int(status) < 400 and target:
            to_host = urlparse(target).netloc.lower() or host  # relative Location stays on the same host
            redirects.append((int(status), host, to_host))
        hs.paths.add(u.path)
        try:
            body = _body(resp.get("content") or {})
        except (ValueError, UnicodeError):
            body = None
        if body:
            bodies.append(
                dict(
                    url=url,
                    host=host,
                    mime=(resp.get("content") or {}).get("mimeType", ""),
                    body=body,
                    rtype="document" if _is_document(e) else e.get("_resourceType", ""),
                )
            )
    return Har(
        path=path,
        rel=rel,
        filed_under=filed_under,
        creator=(log.get("creator") or {}).get("name"),
        page_url=page_url,
        doc_hosts={urlparse(u).netloc.lower() for u in live_docs},
        replay=title.startswith("file:") or (bool(docs) and not live_docs),
        started=entries[0].get("startedDateTime") if entries else None,
        hosts=hosts,
        bodies=bodies,
        redirects=redirects,
        requests=requests,
    )


def main_document(har: Har) -> tuple[str, bytes] | None:
    """URL and body of the first HTML document with content (for items that have only a HAR)."""
    for b in har.bodies:
        if b["rtype"] == "document" and b["body"].lstrip()[:1] == b"<":
            return b["url"], b["body"]
    return None


def har_features(rec: Record, har: Har, page_urls: list[str]) -> None:
    """Hosts, server IPs and headers, third-party hosts, path patterns, CDN/push/Bunny ids, ad ids in URLs."""
    rec.source("har", har.rel)
    if har.routed:
        rec.info["notes"].append(f"HAR {har.rel} routed here from item {har.filed_under} by page URL")
    if har.replay:
        rec.info["notes"].append(f"HAR {har.rel} was recorded from a local file, not the live site")
    rec.timestamp("har.started", har.started)
    rec.info["collector"]["har_creator"] = har.creator
    if har.page_url and har.page_url.startswith("http") and not har.replay:
        page_urls.append(har.page_url)
    first_party = {reg_domain(urlparse(u).netloc) for u in page_urls if u}
    for host, hs in har.hosts.items():
        rec.add("har_host_all", host)
        if is_public_host(host):
            continue
        rec.add("har_host", host)
        for ip in hs.ips:
            rec.add("server_ip_shared_infra" if is_shared_infra_ip(ip) else "server_ip", ip)
        for sv in hs.server:
            if sv != "server=cloudflare":
                rec.add("server_header", sv)
        if reg_domain(host) not in first_party:
            rec.add("third_party_host", host)
        for p in hs.paths:
            pp = path_pattern(p)
            if pp.count("/") >= 2 and not STATIC_IMAGE_EXT.search(pp):
                rec.add("url_path_pattern", pp[:120])
            add_cdn_and_push_ids(rec, host, p)
        bunny = re.match(r"(vz-[0-9a-f\-]+)\.b-cdn\.net", host)
        if bunny:
            rec.add("bunny_zone", bunny.group(1))
    redirect_features(rec, har, first_party)
    for host, hs in har.hosts.items():
        for p in hs.paths:
            m = re.search(r"/pagead/(?:1p-)?conversion/(\d{9,12})", p)
            if m:
                rec.add("google_ads_id", "AW-" + m.group(1))
            m = re.search(r"/signals/config/(\d{12,17})", p)
            if m:
                rec.add("fb_pixel", m.group(1))


def redirect_features(rec: Record, har: Har, first_party: set[str]) -> None:
    """Redirect chains: the hosts a visitor passes through (trackers, cloakers, shorteners) and the hop pattern.

    `redirect_host` is a non-public host that answered with a redirect; such hops are
    the operator's tracker or cloaker even when the landing domain rotates.
    `redirect_chain` is the hop pattern ("302 3p>1p"), which shows the delivery setup.
    """

    def role(host: str) -> str:
        return "1p" if reg_domain(host) in first_party else "3p"

    hops = []
    for status, src, dst in har.redirects:
        if is_public_host(src):
            continue
        rec.add("redirect_host", src)
        hops.append(f"{status} {role(src)}>{role(dst)}")
    if hops:
        rec.add("redirect_chain", " | ".join(hops[:6]))


def add_cdn_and_push_ids(rec: Record, host: str, path: str) -> None:
    """Landing-CDN tenant/landing path (/_cdn/production/landing-cdn/<tenant>/<uuid>) and push-SDK clients."""
    m = re.search(r"/_cdn/production/landing-cdn/([^/]+)/([0-9a-f\-]{36})", path)
    if m:
        rec.add("cdn_tenant", m.group(1))
        rec.add("cdn_landing_path", m.group(1) + "/" + m.group(2))
    m = re.search(r"/clients/([0-9a-f\-]{36})/", path)
    if m:
        rec.add("push_sdk_client", host + "/" + m.group(1))
