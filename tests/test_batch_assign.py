"""Batch assignment, pasted URLs, thumbnails and timeline in the API (synthetic fixtures only)."""

import io
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from ftf import pipeline

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "materials")


@pytest.fixture(scope="module")
def client_run(tmp_path_factory):
    from ftf import api

    runs = tmp_path_factory.mktemp("runs")
    r = pipeline.new_run(
        str(runs),
        dict(
            data=os.path.abspath(FIXTURES),
            features=None,
            rdap=None,
            config=pipeline.DEFAULT_CONFIG,
            state=None,
            no_video=True,
            jobs=2,
        ),
    )
    pipeline.execute(r)
    mp = pytest.MonkeyPatch()
    mp.setattr(api, "RUNS_DIR", str(runs))
    yield TestClient(api.app), r
    mp.undo()


def _page(name: str) -> bytes:
    with open(os.path.join(FIXTURES, name, "page.html"), "rb") as fh:
        return fh.read()


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


def test_batch_assigns_every_material_and_proposes_a_new_campaign(client_run):
    c, run = client_run
    # two copies of campaign A, one copy of campaign B, each in its own folder (a folder upload)
    files = [
        ("files", ("a1/page.html", _page("campaign_a_v1"), "text/html")),
        ("files", ("a2/page.html", _page("campaign_a_v2"), "text/html")),
        ("files", ("b1/page.html", _page("campaign_b_v1"), "text/html")),
    ]
    res = c.post(f"/api/runs/{run.id}/assign", files=files)
    assert res.status_code == 200, res.text
    body = res.json()
    assert len(body["items"]) == 3
    decisions = {i["extracted_from"]: i["levels"]["campaign"] for i in body["items"]}
    assert set(decisions["a1"]["group"]) == {"campaign_a_v1", "campaign_a_v2"}
    assert set(decisions["b1"]["group"]) == {"campaign_b_v1", "campaign_b_v2"}
    groups = body["batch_groups"]["campaign"]
    assert len(groups) == 1 and groups[0]["size"] == 2
    assert groups[0]["decision"] == "joins_known"  # both copies of A are known
    assert groups[0]["links"] and groups[0]["links"][0]["linked"]


def test_new_materials_linked_only_to_each_other_are_a_proposed_campaign(client_run):
    c, run = client_run
    # two pages of a campaign the run has never seen: same domain, no link to the known ones
    html = (
        b"<!DOCTYPE html>\n<!-- saved from url=(0035)https://nowa-kampania.example/oferta -->\n"
        b"<html><head><title>Nowa oferta</title></head><body><p>Fikcyjna oferta testowa %d.</p></body></html>"
    )
    files = [("files", ("n1/page.html", html % 1, "text/html")), ("files", ("n2/page.html", html % 2, "text/html"))]
    body = c.post(f"/api/runs/{run.id}/assign", files=files).json()
    assert all(i["levels"]["campaign"]["decision"] == "new" for i in body["items"])
    groups = body["batch_groups"]["campaign"]
    assert len(groups) == 1 and groups[0]["decision"] == "new_campaign" and groups[0]["known_groups"] == []
    assert groups[0]["representative"] in groups[0]["members"]
    fams = {p["family"] for lk in groups[0]["links"] for p in lk["decisive"] + lk["supporting"]}
    assert "shared_domain" in fams


def test_pasted_url_is_matched_by_domain_without_opening_it(client_run, monkeypatch):
    c, run = client_run
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("the URL must not be opened"))
    body = c.post(
        f"/api/runs/{run.id}/assign",
        data={"urls": "https://zysk-alpha.example/oferta/12345?utm_source=fb\nprzepisy.example"},
    ).json()
    by_input = {i["extracted_from"]: i for i in body["items"]}
    alpha = by_input["https://zysk-alpha.example/oferta/12345?utm_source=fb"]
    assert "page_reg_domain" in alpha["feature_types"] and "landing_path_pattern" in alpha["feature_types"]
    assert alpha["levels"]["campaign"]["decision"] == "attach"
    assert set(alpha["levels"]["campaign"]["group"]) == {"campaign_a_v1", "campaign_a_v2"}
    assert by_input["przepisy.example"]["levels"]["campaign"]["group"] == ["unrelated_page"]


def test_upload_without_files_or_urls_is_rejected(client_run):
    c, run = client_run
    assert c.post(f"/api/runs/{run.id}/assign").status_code == 400


def test_media_served_for_uploaded_screenshot_and_not_outside(client_run):
    c, run = client_run
    files = [
        ("files", ("shot/page.html", _page("unrelated_page"), "text/html")),
        ("files", ("shot/screen.png", _png(), "image/png")),
    ]
    body = c.post(f"/api/runs/{run.id}/assign", files=files).json()
    media = body["items"][0]["media"]
    assert len(media) == 1
    r = c.get(media[0])
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get(f"/api/runs/{run.id}/media", params={"item": "../../etc/passwd", "n": 0}).status_code == 404


def test_campaign_detail_has_timeline_representative_and_weakest_link(client_run):
    c, run = client_run
    camps = c.get(f"/api/runs/{run.id}/campaigns").json()
    g = camps["groups"][0]
    assert g["representative"] in [m["id"] for m in g["members"]] and g["weakest_link"] > 0
    detail = c.get(f"/api/runs/{run.id}/campaigns/{g['id']}").json()
    assert "timeline" in detail and set(detail["timeline"]) >= {"first_seen", "last_seen", "first_registered"}
    assert all("media" in m and "first_seen" in m for m in detail["members"])


def test_media_thumbnail_is_a_smaller_jpeg(client_run):
    c, run = client_run
    files = [
        ("files", ("shot2/page.html", _page("unrelated_page"), "text/html")),
        ("files", ("shot2/screen.png", _png(), "image/png")),
    ]
    media = c.post(f"/api/runs/{run.id}/assign", files=files).json()["items"][0]["media"]
    r = c.get(media[0] + "&w=120")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_media_never_serves_html_or_svg_renamed_as_an_image(client_run):
    c, run = client_run
    files = [
        ("files", ("bad/page.html", _page("unrelated_page"), "text/html")),
        ("files", ("bad/fake.png", b"<html><script>alert(1)</script></html>", "image/png")),
        ("files", ("bad/logo.png", b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>', "image/png")),
    ]
    body = c.post(f"/api/runs/{run.id}/assign", files=files).json()
    assert body["items"][0]["media"] == []
    assert "risk_flags" in body["items"][0] and "archives" in body


def test_discovery_round_endpoints_only_serve_round_media(tmp_path, monkeypatch) -> None:
    import json

    from fastapi.testclient import TestClient
    from PIL import Image

    import ftf.api as api

    rnd = tmp_path / "20260101T000000Z"
    (rnd / "media").mkdir(parents=True)
    Image.new("RGB", (40, 30), "red").save(rnd / "media" / "a.png")
    (rnd / "media" / "evil.png").write_text("<svg onload=alert(1)>")
    (rnd / "summary.json").write_text(
        json.dumps({"ads": 1, "attached": [], "formed": [], "keywords": ["x", "page:1 (C-1)"]})
    )
    ad = {"ad_archive_id": "1", "page_name": "P", "body": ["tekst reklamy dość długi żeby był"], "query": "x"}
    (rnd / "ads.jsonl").write_text(json.dumps(ad) + "\n")
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "fb_1.json").write_text(
        json.dumps(
            {
                "id": "fb_1",
                "title": "",
                "text": "",
                "features": {},
                "sources": {"media": ["20260101T000000Z/media/a.png"]},
            }
        )
    )
    monkeypatch.setattr(api, "DISCOVER_ROOT", str(tmp_path))
    c = TestClient(api.app)
    rounds = c.get("/api/discover/rounds").json()
    assert rounds[0]["keywords"] == ["x"] and rounds[0]["followed_pages"] == 1
    card = c.get("/api/discover/rounds/20260101T000000Z").json()["cards"][0]
    assert card["library_url"].endswith("id=1") and card["campaign"] is None
    assert c.get(card["thumb"]).headers["content-type"] == "image/jpeg"
    assert c.get("/api/discover/media/20260101T000000Z/media/evil.png").status_code == 404
    assert c.get("/api/discover/media/20260101T000000Z/summary.json").status_code == 404
    assert c.get("/api/discover/rounds/%2e%2e%2fx").status_code == 404
    assert c.get("/api/discover/rounds/notaround").status_code == 404
