"""Certificate Transparency over crt.sh, with an on-disk cache.

Only registered domain names are sent out, to crt.sh (public CT log data), as for RDAP.
Nothing else from the materials leaves the machine.

Two features (more_ideas.md item 5; Infoblox / PhishLumos pivot on certificates):

  cert_san_shared  registered domains listed together on one certificate that is not a CDN or
                   shared-hosting certificate. Someone asked for that certificate for all of
                   them, so it is an operator id. Every domain on the certificate is a value
                   (its own included), so both materials carry the same value.
  cert_batch       issuer + notBefore in a 10-minute bucket (plus a bucket shifted by 5 minutes,
                   so two certificates 3 minutes apart across a bucket edge still meet); a CA
                   that dates certificates at midnight gives a day value instead.
                   Large CAs issue thousands per minute: corroboration only.

Cache records (data/ct_cache.json, gitignored):

  {"status": 200, "fetched": "...", "rows": [{"issuer_ca_id": ..., "issuer_name": "...",
   "common_name": "...", "name_value": "...", "not_before": "...", "entry_timestamp": "...",
   "serial_number": "..."}]}

The raw crt.sh rows (trimmed to these fields, at most MAX_ROWS per domain) are kept so the
filters below can change without asking crt.sh again. Platform apexes (netlify.app,
translate.goog ...) are never looked up: their certificates belong to the platform.

status is the HTTP status, -1 for a network error, 206 for a cut-off JSON answer read in part.
Only 200 is cached; anything else is retried on the next run. crt.sh is slow and often answers
502 under load, so every query is tried twice and partial answers are kept for this run.

  python -I -m ftf.enrich.ct DOMAIN ...            # look up and print
  python -I -m ftf.enrich.ct --offline DOMAIN ...  # cache only
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
import urllib.parse

from ftf.enrich.rdap import DEFAULT_CACHE as _RDAP_CACHE
from ftf.enrich.rdap import Fetch, _clean, _now, _read_json, _write_json
from ftf.enrich.rdap import http_fetch as _rdap_fetch

DEFAULT_CACHE = os.path.join(os.path.dirname(_RDAP_CACHE), "ct_cache.json")
CRTSH_URL = "https://crt.sh/?q={q}&output=json"
USER_AGENT = "follow-the-fake/0.1 (ct lookup)"

MAX_ROWS = 600  # earliest 100 + latest 500 rows; big media domains have thousands
ROW_FIELDS = (
    "issuer_ca_id",
    "issuer_name",
    "common_name",
    "name_value",
    "not_before",
    "entry_timestamp",
    "serial_number",
)
PLATFORM_APEX = re.compile(
    r"^(translate\.goog|blogspot\.[a-z.]+|r2\.dev|wixsite\.com|myshopify\.com|"
    r"weebly\.com|webflow\.io|carrd\.co|glitch\.me|onrender\.com|azurewebsites\.net)$"
)
_HOSTNAME = re.compile(r"^(\*\.)?[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
MAX_SAN_NAMES = 20  # more names than this: shared hosting or CDN bundle
MAX_LE_DOMAINS = 5  # Let's Encrypt cert for more registered domains: multi-tenant hosting
BUCKET_MIN = 10
# CDN and multi-tenant hosting certificates: their SAN list mixes unrelated customers.
_CDN_ISSUER = re.compile(r"cloudflare", re.I)
_CDN_NAME = re.compile(
    r"(^|\.)(cloudflaressl\.com|cloudflare\.net|cloudflare-dns\.com|fastly\.net|"
    r"akamai(?:edge)?\.net|edgekey\.net|azureedge\.net|cloudfront\.net|herokuapp\.com|"
    r"netlify\.app|vercel\.app|pages\.dev|github\.io|web\.app|firebaseapp\.com|"
    r"wixsite\.com|myshopify\.com|hostingersite\.com|wpengine\.com|"
    r"squarespace\.com|webflow\.io|b-cdn\.net)$",
    re.I,
)


def http_fetch(url: str, timeout: float) -> tuple[int, bytes]:
    return _rdap_fetch(url, timeout)  # same urllib fetch, json Accept is harmless for crt.sh


def _reg(name: str) -> str | None:
    """Registered domain of a certificate name (wildcards and subdomains folded)."""
    from ftf.generic import _SECOND_LEVEL

    labels = [x for x in name.lower().strip().lstrip("*.").rstrip(".").split(".") if x]
    if len(labels) < 2:
        return None
    n = 3 if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2 else 2
    return ".".join(labels[-n:])


def _issuer_short(issuer_name: str) -> str:
    # "C=PL, O=Firma sp. z o.o., CN=CA 1": values may hold commas, so split before each KEY=
    parts = {
        k: v.strip().strip('"').rstrip(",").strip()
        for k, v in re.findall(r"(?:^|,\s*)([A-Za-z]+)=((?:[^,]|,(?!\s*[A-Za-z]+=))*)", issuer_name or "")
    }
    return " ".join(x for x in (parts.get("O"), parts.get("CN")) if x) or issuer_name or "?"


def _parse_partial(body: bytes) -> list[dict] | None:
    """Objects of a JSON array that was cut off (crt.sh drops connections on big answers)."""
    text = body.decode("utf-8", errors="replace")
    start = text.find("[")
    if start < 0:
        return None
    dec, out, i = json.JSONDecoder(), [], start + 1
    while True:
        while i < len(text) and text[i] in " \r\n\t,":
            i += 1
        try:
            obj, i = dec.raw_decode(text, i)
        except ValueError:
            break
        if isinstance(obj, dict):
            out.append(obj)
    return out or None


def summarise(rows: list[dict]) -> list[dict]:
    """One entry per certificate (precertificate and leaf share issuer + serial)."""
    certs: dict[tuple, dict] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        key = (r.get("issuer_ca_id"), r.get("serial_number") or r.get("id"))
        # TLS host names only: an identity search also returns S/MIME certificates (e-mail, org name)
        names = {n.strip().lower() for n in str(r.get("name_value") or "").split("\n")}
        names.add(str(r.get("common_name") or "").strip().lower())
        names = {n for n in names if _HOSTNAME.match(n)}
        if not names:
            continue
        nb = str(r.get("not_before") or "")
        # CAs that date certificates at midnight say nothing about the hour: use the log entry time
        when = r.get("entry_timestamp") if nb.endswith("T00:00:00") and r.get("entry_timestamp") else nb
        c = certs.setdefault(
            key, {"issuer": _issuer_short(r.get("issuer_name") or ""), "not_before": when or None, "names": set()}
        )
        if when and (not c["not_before"] or when < c["not_before"]):
            c["not_before"] = when
        c["names"] |= names
    out = []
    for c in certs.values():
        names = c.pop("names")
        cdn = bool(_CDN_ISSUER.search(c["issuer"])) or any(_CDN_NAME.search(n.lstrip("*.")) for n in names)
        out.append(
            {
                **c,
                "n_names": len(names),
                "cdn": cdn,
                "domains": sorted({d for d in map(_reg, names) if d})[: MAX_SAN_NAMES + 1],
            }
        )
    return sorted(out, key=lambda c: (c.get("not_before") or "", c["issuer"]))


def _trim(rows: list) -> list[dict]:
    rows = sorted((r for r in rows if isinstance(r, dict)), key=lambda r: str(r.get("entry_timestamp") or ""))
    if len(rows) > MAX_ROWS:
        rows = rows[:100] + rows[-(MAX_ROWS - 100) :]
    return [{k: r.get(k) for k in ROW_FIELDS if r.get(k) is not None} for r in rows]


def is_platform(domain: str) -> bool:
    """A platform apex or a tenant on it: the certificate is the platform's wildcard."""
    from ftf.generic import MULTI_TENANT_APEX, is_shared_host

    tail = ".".join(domain.split(".")[-2:])
    return bool(
        PLATFORM_APEX.match(domain)
        or PLATFORM_APEX.match(tail)
        or MULTI_TENANT_APEX.match(tail)
        or is_shared_host(domain)
    )


class Ct:
    """crt.sh lookups with a JSON cache, one request at a time, min_interval apart, retried once."""

    def __init__(
        self,
        cache_path: str = DEFAULT_CACHE,
        offline: bool = False,
        timeout: float = 45.0,
        min_interval: float = 2.0,
        retry_wait: float = 5.0,
        fetch: Fetch | None = None,
    ):
        self.cache_path = cache_path
        self.offline = offline
        self.timeout = timeout
        self.min_interval = min_interval
        self.retry_wait = retry_wait
        self.fetch = fetch or http_fetch
        self.cache = _read_json(cache_path)
        self.cache.setdefault("domains", {})
        self._last = 0.0
        self._lock = threading.Lock()

    def _wait_turn(self) -> None:
        with self._lock:
            slot = max(time.monotonic(), self._last + self.min_interval)
            self._last = slot
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _fetch_one(self, domain: str) -> dict:
        url = CRTSH_URL.format(q=urllib.parse.quote(domain, safe=""))
        best: dict = {"status": -1}
        for attempt in range(2):
            self._wait_turn()
            status, body = self.fetch(url, self.timeout)
            if status == 200:
                try:
                    rows = json.loads(body or b"[]")
                    return {"status": 200, "fetched": _now(), "rows": _trim(rows if isinstance(rows, list) else [])}
                except ValueError:
                    rows = _parse_partial(body)
                    if rows:
                        best = {"status": 206, "fetched": _now(), "rows": _trim(rows)}
                    else:
                        best = {"status": -2, "fetched": _now()}
            elif best.get("status") != 206:
                best = {"status": status, "fetched": _now()}
            if attempt == 0:
                time.sleep(self.retry_wait)
        return best

    def lookup(self, domains) -> dict[str, dict]:
        """domain -> record for every domain given; network only for domains not cached."""
        out: dict[str, dict] = {}
        for d in sorted({_clean(d) for d in domains} - {None}):
            if is_platform(d):
                continue
            cached = self.cache["domains"].get(d)
            if cached is not None:
                out[d] = cached
            elif not self.offline:
                rec = self._fetch_one(d)
                out[d] = rec
                if rec["status"] == 200:
                    self.cache["domains"][d] = rec
                    _write_json(self.cache_path, self.cache)  # keep what we have if the run stops
        return out


def _bucket(stamp: str | None, shift_min: int = 0) -> str | None:
    try:
        t = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00")) + dt.timedelta(minutes=shift_min)
    except ValueError:
        return None
    return t.replace(minute=t.minute - t.minute % BUCKET_MIN, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M")


def usable_for_san(cert: dict) -> bool:
    if cert.get("cdn") or cert.get("n_names", 0) > MAX_SAN_NAMES:
        return False
    if cert.get("issuer", "").startswith("Let's Encrypt") and len(cert.get("domains") or ()) > MAX_LE_DOMAINS:
        return False
    return len(cert.get("domains") or ()) >= 2


def features_for(domain: str, rec: dict) -> dict[str, set[str]]:
    """cert_san_shared from every certificate of the domain; cert_batch from its first one only
    (renewals of long-lived sites coincide by chance; the batch that matters is at set-up)."""
    san, batch = set(), set()
    certs = [
        c for c in summarise(rec.get("rows") or []) if domain in (c.get("domains") or ())
    ]  # crt.sh full-text hits on other names dropped
    for c in certs:
        if usable_for_san(c):
            san.update(c["domains"])
    first = [c for c in certs if not c.get("cdn") and c.get("not_before")][:1]
    for c in first:
        if str(c["not_before"]).endswith("T00:00:00"):     # CA dates at midnight, no log time: day only
            batch.add(f"{c['issuer']} @ {c['not_before'][:10]} (day)")
            continue
        b0, b5 = _bucket(c["not_before"]), _bucket(c["not_before"], 5)
        if b0:
            batch.add(f"{c['issuer']} @ {b0}")
        if b5:
            batch.add(f"{c['issuer']} @ ~{b5}")
    return {"cert_san_shared": san, "cert_batch": batch}


def apply(items, records: dict[str, dict]) -> int:
    """Add cert_san_shared and cert_batch to items (by Item.domain); returns items with a CT record."""
    hit = 0
    for it in items:
        d = (it.domain or "").lower()
        rec = records.get(d)
        if not rec or rec.get("status") not in (200, 206):
            continue
        hit += 1
        for t, vals in features_for(d, rec).items():
            if vals:
                it.features.setdefault(t, set()).update(vals)
    return hit


def enrich(
    items, live: bool = False, offline: bool = False, cache_path: str = DEFAULT_CACHE, client: Ct | None = None
) -> dict:
    """Look up item domains (cache, then crt.sh unless offline) and add CT features. Returns counts."""
    if not (live or offline):
        return {"domains": 0, "items_with_ct": 0}
    domains = {it.domain for it in items if it.domain}
    client = client or Ct(cache_path, offline=offline)
    records = client.lookup(domains)
    hit = apply(items, records)
    return {"domains": len(domains), "items_with_ct": hit, "records": len(records)}


def main(argv: list[str] | None = None) -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="ftf.enrich.ct")
    ap.add_argument("domains", nargs="+")
    ap.add_argument("--offline", action="store_true", help="cache only, no network")
    ap.add_argument("--cache", default=DEFAULT_CACHE)
    a = ap.parse_args(argv)
    print(json.dumps(Ct(a.cache, offline=a.offline).lookup(a.domains), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    import sys

    main(sys.argv[1:])
