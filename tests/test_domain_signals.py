"""domain_stem (offline) and crt.sh certificate features with a fake fetcher (no network)."""

import json
from pathlib import Path

from ftf import generic
from ftf.enrich import ct
from ftf.graph import Item


def _item(i, domain):
    return Item(
        id=i, parent=i, title="", domain=domain, observed=None, features={"page_reg_domain": {domain}} if domain else {}
    )


def test_domain_stem_siblings():
    s = generic.domain_stem
    assert s("aportunex-app.example") == s("aportunexapp.test") == "aportunex"
    assert s("polkavirexuno-pl.example") == "polkavirexuno"
    assert s("polkavirexuno24.example") == "polkavirexuno"
    assert s("aportunex-official.com.pl") == "aportunex"
    assert s("tenantname.netlify.app") == "tenantname"
    assert s("netlify.app") is None
    assert s("short.example") is None  # < 6 letters
    assert s("bitcoin-pro.example") is None  # stoplist
    assert s("revolut-app.example") is None
    assert s("apple.example") is None and s(None) is None


def test_add_domain_stems():
    items = [
        _item("a", "aportunex-app.example"),
        _item("b", "aportunexapp.test"),
        _item("c", "x.example"),
        _item("d", None),
    ]
    assert generic.add_domain_stems(items) == 2
    assert items[0].features["domain_stem"] == items[1].features["domain_stem"] == {"aportunex"}
    assert "domain_stem" not in items[2].features


def _row(cid, serial, issuer, names, nb):
    return {
        "issuer_ca_id": cid,
        "issuer_name": issuer,
        "common_name": names[0],
        "name_value": "\n".join(names),
        "id": hash(serial) & 0xFFFF,
        "not_before": nb,
        "serial_number": serial,
    }


LE = "C=US, O=Let's Encrypt, CN=R11"
CF = "C=US, O=Cloudflare, Inc., CN=Cloudflare TLS Issuing ECC CA 1"
ANSWERS = {
    "one.example": [
        _row(1, "s1", LE, ["one.example", "*.one.example", "two.example"], "2026-10-08T17:44:04"),
        _row(1, "s1", LE, ["one.example", "*.one.example", "two.example"], "2026-10-08T17:44:04"),
        _row(2, "cf", CF, ["one.example", "unrelated.example"], "2026-10-08T17:50:00"),
    ],
    "two.example": [_row(1, "s1", LE, ["one.example", "two.example"], "2026-10-08T17:44:04")],
    "three.example": [
        _row(1, "s3", LE, ["three.example"], "2026-10-08T17:49:30"),
        _row(1, "s3r", LE, ["three.example"], "2026-12-30T09:00:00"),
    ],  # renewal
    "day.example": [_row(4, "d1", "C=GB, O=Sectigo Limited, CN=DV E36", ["day.example"], "2026-10-08T00:00:00")],
    "media.example": [
        dict(
            _row(
                3,
                "m1",
                "C=PL, O=Firma sp. z o.o., CN=Firma CA",
                ["media.example", "x@other.example", "Firma sp. z o.o."],
                "2026-10-08T00:00:00",
            ),
            entry_timestamp="2026-10-08T17:46:10.123",
        )
    ],
    "host.example": [_row(1, "s4", LE, ["host.example"] + [f"c{i}.example" for i in range(25)], "2026-01-01T00:00:00")],
}


class FakeNet:
    def __init__(self, fail_first=()):
        self.calls, self.fail_first = [], set(fail_first)

    def __call__(self, url, timeout):
        self.calls.append(url)
        d = url.split("q=")[1].split("&")[0]
        if d in self.fail_first:
            self.fail_first.discard(d)
            return 502, b""
        if d == "cut.example":
            body = json.dumps([_row(1, "s9", LE, ["cut.example", "sib.example"], "2026-10-08T10:00:00")] * 2)
            return 200, body[:-40].encode()  # connection dropped mid-answer
        if d in ANSWERS:
            return 200, json.dumps(ANSWERS[d]).encode()
        return -1, b""


def test_lookup_cache_retry_partial(tmp_path):
    cache = str(tmp_path / "ct_cache.json")
    net = FakeNet(fail_first={"two.example"})
    client = ct.Ct(cache, fetch=net, min_interval=0, retry_wait=0)
    out = client.lookup(
        [
            "one.example",
            "two.example",
            "cut.example",
            "down.example",
            "10.0.0.1",
            "x.netlify.app",
            "page.translate.goog",
        ]
    )
    assert not any("netlify" in c or "goog" in c for c in net.calls)  # platform certificates are not asked for
    assert out["two.example"]["status"] == 200 and len([c for c in net.calls if "two.example" in c]) == 2
    one = out["one.example"]["rows"]
    assert len(ct.summarise(one)) == 2  # precert + leaf folded into one
    assert out["cut.example"]["status"] == 206
    assert ct.summarise(out["cut.example"]["rows"])[0]["domains"] == ["cut.example", "sib.example"]
    assert out["down.example"]["status"] == -1
    assert "10.0.0.1" not in out
    saved = json.loads(Path(cache).read_text())["domains"]
    assert set(saved) == {"one.example", "two.example"}  # partial and failed answers are retried later

    net2 = FakeNet()
    off = ct.Ct(cache, offline=True, fetch=net2).lookup(["one.example", "three.example"])
    assert set(off) == {"one.example"} and net2.calls == []


def test_features_and_exclusions(tmp_path):
    items = [
        _item(i, d)
        for i, d in enumerate(["one.example", "two.example", "three.example", "host.example", "media.example",
                                       "day.example"])
    ]
    client = ct.Ct(str(tmp_path / "c.json"), fetch=FakeNet(), min_interval=0, retry_wait=0)
    counts = ct.enrich(items, live=True, client=client)
    assert counts["items_with_ct"] == 6
    one, two, three, host, media, day = (it.features for it in items)
    assert day["cert_batch"] == {"Sectigo Limited DV E36 @ 2026-10-08 (day)"}
    assert one["cert_san_shared"] == two["cert_san_shared"] == {"one.example", "two.example"}
    assert "unrelated.example" not in one["cert_san_shared"]  # Cloudflare cert left out
    assert "cert_san_shared" not in three and "cert_san_shared" not in host  # single name / > 20 names
    # 17:44 and 17:49 fall in one 10-minute bucket; the Cloudflare cert gives no batch value
    assert one["cert_batch"] & three["cert_batch"]
    assert not any("Cloudflare" in v for v in one["cert_batch"])
    assert not any("2026-12-30" in v for v in three["cert_batch"])  # only the first certificate
    assert "cert_san_shared" not in media  # e-mail / org names are not hosts
    assert "Firma sp. z o.o. Firma CA @ 2026-10-08T17:40" in media["cert_batch"]  # midnight date -> log time


def test_enrich_off_by_default():
    items = [_item("a", "one.example")]
    assert ct.enrich(items)["items_with_ct"] == 0 and items[0].features.keys() == {"page_reg_domain"}
