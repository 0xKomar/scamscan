"""Domain registration data over RDAP, with an on-disk cache.

Only registered domain names are sent out, to the registry's RDAP server found
through the IANA bootstrap file; that is public registry data. Nothing else
from the materials leaves the machine.

Records have the shape of the saved summary file (`--rdap FILE`):

  {"status": 200, "events": {"registration": "...", ...}, "ns": [...],
   "status_flags": [...], "registrar": ["Name"], "iana_id": ["472"], "fetched": "..."}

status is the HTTP status, -1 for a network error, 0 when the TLD has no RDAP server.
Only 200 and 404 are cached; anything else is retried on the next run.

  python -I -m ftf.enrich.rdap DOMAIN ...            # look up and print
  python -I -m ftf.enrich.rdap --offline DOMAIN ...  # cache only
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import http.client
import ipaddress
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_CACHE = os.path.join(HERE, "data", "rdap_cache.json")
BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
BOOTSTRAP_MAX_AGE = 7 * 86400
USER_AGENT = "follow-the-fake/0.1 (rdap lookup)"

# fetch(url, timeout) -> (status, body bytes); replaced by a fake in tests
Fetch = Callable[[str, float], "tuple[int, bytes]"]


def http_fetch(url: str, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/rdap+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (OSError, ValueError, http.client.HTTPException):  # network failure is reported as status -1
        return -1, b""


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def parse_rdap(body: dict) -> dict:
    """The fields we use from an RDAP domain response."""
    rec: dict = {
        "events": {e.get("eventAction"): e.get("eventDate") for e in body.get("events") or [] if e.get("eventAction")},
        "ns": sorted({(n.get("ldhName") or "").lower().rstrip(".") for n in body.get("nameservers") or []} - {""}),
        "status_flags": list(body.get("status") or []),
    }
    for ent in body.get("entities") or []:
        if "registrar" in (ent.get("roles") or []):
            vcard = (ent.get("vcardArray") or [None, []])[1] or []
            names = [x[3] for x in vcard if isinstance(x, list) and len(x) > 3 and x[0] == "fn" and x[3]]
            if names:
                rec["registrar"] = names
            ids = [p.get("identifier") for p in ent.get("publicIds") or [] if p.get("identifier")]
            if ids:
                rec["iana_id"] = ids
    return rec


class Rdap:
    """RDAP lookups with a JSON cache, ~1 request/s per server and a timeout per request."""

    def __init__(
        self,
        cache_path: str = DEFAULT_CACHE,
        offline: bool = False,
        timeout: float = 15.0,
        min_interval: float = 1.0,
        fetch: Fetch | None = None,
    ):
        self.cache_path = cache_path
        self.offline = offline
        self.timeout = timeout
        self.min_interval = min_interval
        self.fetch = fetch or http_fetch
        self.cache = _read_json(cache_path)
        self.cache.setdefault("domains", {})
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._servers: dict[str, str] | None = None

    # ------------------------------------------------------------ bootstrap
    def servers(self) -> dict[str, str]:
        """TLD -> RDAP base URL, from the IANA bootstrap file (cached for a week)."""
        if self._servers is not None:
            return self._servers
        boot = self.cache.get("bootstrap") or {}
        age = time.time() - float(boot.get("fetched_ts") or 0)
        if not self.offline and (not boot.get("services") or age > BOOTSTRAP_MAX_AGE):
            status, body = self.fetch(BOOTSTRAP_URL, self.timeout)
            try:
                services = json.loads(body)["services"] if status == 200 else None
            except (ValueError, KeyError, TypeError):
                services = None
            if services:
                boot = {"fetched_ts": time.time(), "services": services}
                self.cache["bootstrap"] = boot
        self._servers = {}
        for tlds, urls in boot.get("services") or []:
            url = next((u for u in urls if u.startswith("https://")), urls[0] if urls else None)
            for t in tlds:
                if url:
                    self._servers[t.lower()] = url if url.endswith("/") else url + "/"
        return self._servers

    def server_for(self, domain: str) -> str | None:
        labels = domain.split(".")
        servers = self.servers()
        for i in range(1, len(labels)):  # longest matching suffix
            base = servers.get(".".join(labels[i:]))
            if base:
                return base
        return None

    # ------------------------------------------------------------ lookups
    def _wait_turn(self, base: str) -> None:
        with self._lock:
            slot = max(time.monotonic(), self._last.get(base, 0.0) + self.min_interval)
            self._last[base] = slot
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _fetch_one(self, domain: str, base: str) -> dict:
        status, body = -1, b""
        for attempt in range(2):
            self._wait_turn(base)
            status, body = self.fetch(base + "domain/" + domain, self.timeout)
            if status != 429:
                break
            time.sleep(3 * self.min_interval * (attempt + 1))
        rec: dict = {"status": status, "fetched": _now()}
        if status == 200:
            try:
                rec.update(parse_rdap(json.loads(body)))
            except (ValueError, AttributeError, TypeError):
                rec["status"] = -2  # unreadable answer, retried next time
        return rec

    def lookup(self, domains) -> dict[str, dict]:
        """domain -> record for every domain given; network only for domains not cached."""
        out: dict[str, dict] = {}
        todo: dict[str, list[str]] = {}
        for d in sorted({_clean(d) for d in domains} - {None}):
            cached = self.cache["domains"].get(d)
            if cached is not None:
                out[d] = cached
            elif self.offline:
                continue
            else:
                base = self.server_for(d)
                if base is None:
                    out[d] = {"status": 0}
                else:
                    todo.setdefault(base, []).append(d)
        if todo:

            def per_server(base: str, names: list[str]) -> None:
                for d in names:
                    rec = self._fetch_one(d, base)
                    with self._lock:
                        out[d] = rec
                        if rec["status"] in (200, 404):
                            self.cache["domains"][d] = rec

            with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(todo))) as pool:
                list(pool.map(lambda kv: per_server(*kv), todo.items()))
        if not self.offline:
            _write_json(self.cache_path, self.cache)
        return out


def _clean(domain: str | None) -> str | None:
    """Registered domain names only: no IPs, no single labels, no ports."""
    d = (domain or "").strip().lower().rstrip(".")
    if not d or "." not in d or ":" in d or "/" in d:
        return None
    try:
        ipaddress.ip_address(d)
        return None
    except ValueError:
        return d


def load_summary(path: str | None) -> dict[str, dict]:
    """A saved summary file (domain -> record), or {}."""
    if not path or not os.path.exists(path):
        return {}
    data = _read_json(path)
    return data.get("domains", data) if isinstance(data, dict) else {}


def _parse_time(stamp: str | None) -> dt.datetime | None:
    if not stamp:
        return None
    try:
        t = dt.datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.UTC)


_CORP = {
    "inc",
    "llc",
    "ltd",
    "limited",
    "co",
    "corp",
    "corporation",
    "gmbh",
    "sa",
    "sro",
    "bv",
    "plc",
    "group",
    "international",
    "dba",
}


def registrar_key(name: str) -> str:
    """Registries spell one registrar differently ("Namecheap Inc." / "NameCheap, Inc."): compare a key."""
    words = re.sub(r"[^a-z0-9]+", " ", name.lower().split(" d/b/a ")[0]).split()
    return " ".join(w for w in words if w not in _CORP) or name.lower()


def apply(items, records: dict[str, dict]) -> int:
    """Add registration features to items (by Item.domain); returns how many items got a record.

    registrar_ns       registrar + nameserver set (as before)
    registrar          registrar name key (lower case, no punctuation or company suffix)
    nameserver_set     sorted nameservers joined by ","
    registration_day   UTC date of registration (YYYY-MM-DD)
    and Item.registered, which the `registration` similarity reads.
    """
    hit = 0
    for it in items:
        rec = records.get((it.domain or "").lower())
        if not rec or rec.get("status") != 200:
            continue
        hit += 1
        registrar = "|".join(rec.get("registrar") or [])
        ns = ",".join(sorted({n.lower().rstrip(".") for n in rec.get("ns") or []}))
        if registrar and ns:
            it.features.setdefault("registrar_ns", set()).add(f"{registrar} / {ns}")
        if registrar:
            it.features.setdefault("registrar", set()).add(registrar_key(registrar))
        if ns:
            it.features.setdefault("nameserver_set", set()).add(ns)
        reg = _parse_time((rec.get("events") or {}).get("registration"))
        if reg:
            it.registered = reg
            it.features.setdefault("registration_day", set()).add(reg.astimezone(dt.UTC).date().isoformat())
    return hit


def enrich(
    items,
    summary_path: str | None = None,
    live: bool = False,
    offline: bool = False,
    cache_path: str = DEFAULT_CACHE,
    client: Rdap | None = None,
) -> dict:
    """Saved summary first, then (if live) the cache and RDAP for domains still missing. Returns counts."""
    records = {k.lower(): v for k, v in load_summary(summary_path).items()}
    looked_up = 0
    if live:
        missing = {
            it.domain for it in items if it.domain and (records.get(it.domain.lower()) or {}).get("status") != 200
        }
        client = client or Rdap(cache_path, offline=offline)
        found = client.lookup(missing)
        looked_up = len(found)
        for d, rec in found.items():
            if rec.get("status") == 200 or d not in records:
                records[d] = rec
    hit = apply(items, records)
    domains = {it.domain for it in items if it.domain}
    return {"domains": len(domains), "items_with_rdap": hit, "live_records": looked_up}


def main(argv: list[str] | None = None) -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="ftf.enrich.rdap")
    ap.add_argument("domains", nargs="+")
    ap.add_argument("--offline", action="store_true", help="cache only, no network")
    ap.add_argument("--cache", default=DEFAULT_CACHE)
    a = ap.parse_args(argv)
    print(json.dumps(Rdap(a.cache, offline=a.offline).lookup(a.domains), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    import sys

    main(sys.argv[1:])
