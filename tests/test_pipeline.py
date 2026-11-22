"""End-to-end tests on synthetic materials (tests/fixtures/materials)."""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ftf import pipeline

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "materials")


@pytest.fixture(scope="module")
def run(tmp_path_factory):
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
    return r


def test_every_stage_finishes_and_leaves_its_artifact(run):
    assert run.status == "done"
    for st in run.stages:
        assert st.status == "done", (st.name, st.error)
        for a in st.artifacts:
            assert os.path.exists(run.path(a.rstrip("/"))), a


def test_campaigns_are_recovered_and_unrelated_page_stays_alone(run):
    graph = json.loads(Path(run.path("05_group", "graph.json")).read_text(encoding="utf-8"))
    groups = sorted(sorted(g["members"]) for g in graph["levels"]["campaign"]["groups"])
    assert groups == [["campaign_a_v1", "campaign_a_v2"], ["campaign_b_v1", "campaign_b_v2"]]
    assert graph["levels"]["campaign"]["singletons"] == ["unrelated_page"]


def test_every_link_carries_its_evidence(run):
    graph = json.loads(Path(run.path("05_group", "graph.json")).read_text(encoding="utf-8"))
    for e in graph["levels"]["campaign"]["edges"]:
        if e["linked"]:
            assert any(h["contribution"] > 0 for h in e["hits"])


def test_api_reads_the_run(run, monkeypatch):
    from ftf import api

    monkeypatch.setattr(api, "RUNS_DIR", os.path.dirname(run.dir))
    c = TestClient(api.app)
    assert c.get(f"/api/runs/{run.id}").json()["status"] == "done"
    camps = c.get(f"/api/runs/{run.id}/campaigns").json()
    assert len(camps["groups"]) == 2
    trace = c.get(f"/api/runs/{run.id}/items/campaign_a_v1").json()
    assert trace["4_5_links_and_groups"]["campaign"]["group"]["size"] == 2
    link = c.get(f"/api/runs/{run.id}/links", params={"a": "campaign_a_v1", "b": "unrelated_page"}).json()
    assert link["linked"] is False


def test_new_material_is_assigned_to_its_campaign(run, monkeypatch, tmp_path):
    from ftf import api

    monkeypatch.setattr(api, "RUNS_DIR", os.path.dirname(run.dir))
    c = TestClient(api.app)
    page = os.path.join(FIXTURES, "campaign_b_v1", "page.html")
    res = c.post(f"/api/runs/{run.id}/assign", files=[("files", ("page.html", Path(page).read_bytes(), "text/html"))]).json()
    camp = res["levels"]["campaign"]
    assert camp["decision"] == "attach"
    assert set(camp["group"]) == {"campaign_b_v1", "campaign_b_v2"}
