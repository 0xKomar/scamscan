"""RDAP enrichment with a fake fetcher (no network)."""

import datetime as dt
import json
from pathlib import Path

from ftf.enrich import rdap
from ftf.graph import Item

BOOT = {"services": [[["example"], ["https://rdap.registry.example/"]], [["test"], ["https://rdap.test/v1"]]]}


def _answer(registrar, ns, reg):
    return {
        "events": [{"eventAction": "registration", "eventDate": reg}],
        "nameservers": [{"ldhName": n} for n in ns],
        "status": ["client transfer prohibited"],
        "entities": [
            {
                "roles": ["registrar"],
                "publicIds": [{"identifier": "472"}],
                "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", registrar]]],
            }
        ],
    }


class FakeNet:
    def __init__(self):
        self.calls = []

    def __call__(self, url, timeout):
        self.calls.append(url)
        if url == rdap.BOOTSTRAP_URL:
            return 200, json.dumps(BOOT).encode()
        if url.endswith("/domain/one.example"):
            return 200, json.dumps(
                _answer("Dynadot Inc", ["NS1.dyna-ns.net.", "ns2.dyna-ns.net"], "2026-10-08T18:18:20Z")
            ).encode()
        if url.endswith("/domain/two.example"):
            return 200, json.dumps(
                _answer("Dynadot Inc", ["ns2.dyna-ns.net", "ns1.dyna-ns.net"], "2026-10-08T20:00:00Z")
            ).encode()
        if url.endswith("/domain/gone.test"):
            return 404, b""
        return -1, b""  # network error


def _item(i, domain):
    return Item(id=i, parent=i, title="", domain=domain, observed=None, features={})


def test_lookup_caches_and_parses(tmp_path):
    cache = str(tmp_path / "rdap_cache.json")
    net = FakeNet()
    client = rdap.Rdap(cache, fetch=net, min_interval=0)
    out = client.lookup(["one.example", "gone.test", "down.example", "10.0.0.1", "nodot", "x.unknowntld"])
    assert out["one.example"]["status"] == 200
    assert out["one.example"]["registrar"] == ["Dynadot Inc"]
    assert out["one.example"]["ns"] == ["ns1.dyna-ns.net", "ns2.dyna-ns.net"]
    assert out["gone.test"]["status"] == 404 and "https://rdap.test/v1/domain/gone.test" in net.calls
    assert out["down.example"]["status"] == -1
    assert out["x.unknowntld"]["status"] == 0
    assert "10.0.0.1" not in out and "nodot" not in out
    saved = json.loads(Path(cache).read_text())["domains"]
    assert set(saved) == {"one.example", "gone.test"}  # errors are retried next time

    net2 = FakeNet()
    again = rdap.Rdap(cache, fetch=net2, min_interval=0).lookup(["one.example"])
    assert again["one.example"]["registrar"] == ["Dynadot Inc"] and net2.calls == []

    off = rdap.Rdap(cache, offline=True, fetch=net2, min_interval=0).lookup(["one.example", "two.example"])
    assert set(off) == {"one.example"} and net2.calls == []


def test_enrich_adds_registration_features(tmp_path):
    items = [_item("a", "one.example"), _item("b", "two.example"), _item("c", None)]
    client = rdap.Rdap(str(tmp_path / "c.json"), fetch=FakeNet(), min_interval=0)
    counts = rdap.enrich(items, None, live=True, client=client)
    assert counts["items_with_rdap"] == 2
    a, b = items[0], items[1]
    assert a.features["registrar"] == {"dynadot"}
    assert a.features["nameserver_set"] == b.features["nameserver_set"] == {"ns1.dyna-ns.net,ns2.dyna-ns.net"}
    assert a.features["registrar_ns"] == {"Dynadot Inc / ns1.dyna-ns.net,ns2.dyna-ns.net"}
    assert a.features["registration_day"] == b.features["registration_day"] == {"2026-10-08"}
    assert a.registered == dt.datetime(2026, 10, 8, 18, 18, 20, tzinfo=dt.UTC)
    assert items[2].features == {}


def test_saved_summary_still_works_without_network(tmp_path):
    summary = tmp_path / "rdap_summary.json"
    summary.write_text(
        json.dumps(
            {
                "one.example": {
                    "status": 200,
                    "registrar": ["R"],
                    "ns": ["a.ns.example"],
                    "events": {"registration": "2026-01-02T03:04:05Z"},
                }
            }
        )
    )
    items = [_item("a", "one.example")]
    rdap.enrich(items, str(summary))  # live off: no client, no network
    assert items[0].features["registrar_ns"] == {"R / a.ns.example"}
    assert items[0].registered.year == 2026


def test_rate_limit_spaces_requests_per_server(tmp_path):
    net = FakeNet()
    client = rdap.Rdap(str(tmp_path / "c.json"), fetch=net, min_interval=0.2)
    client.servers()
    t0 = __import__("time").monotonic()
    client.lookup(["one.example", "two.example", "down.example"])
    assert __import__("time").monotonic() - t0 >= 0.39


def test_registrar_key_ignores_spelling():
    assert rdap.registrar_key("Namecheap Inc.") == rdap.registrar_key("NameCheap, Inc.") == "namecheap"
    assert rdap.registrar_key("PDR Ltd. d/b/a PublicDomainRegistry.com") == "pdr"
    assert rdap.registrar_key("NICENIC INTERNATIONAL GROUP CO., LIMITED") == "nicenic"
