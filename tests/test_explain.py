"""Explanation layer (ftf/explain.py) on the synthetic materials."""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ftf import pipeline
from ftf.explain import Explainer, load_labels
from ftf.graph import Config, edge_at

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
    assert r.status == "done"
    return r


@pytest.fixture(scope="module")
def corpus(run):
    from ftf.run import make_corpus

    return make_corpus(run.path("02_extract", "features"), pipeline.DEFAULT_CONFIG, None, os.path.abspath(FIXTURES))


@pytest.fixture(scope="module")
def ex(run):
    return json.load(open(run.path("06_report", "explanations.json"), encoding="utf-8"))


@pytest.fixture
def client(run, monkeypatch):
    from ftf import api

    monkeypatch.setattr(api, "RUNS_DIR", os.path.dirname(run.dir))
    return TestClient(api.app)


def test_every_family_and_feature_type_has_a_polish_label():
    cfg, labels = Config.load(pipeline.DEFAULT_CONFIG), load_labels()
    assert set(cfg.families) <= set(labels["families"])
    assert set(cfg.type_to_family) <= set(labels["features"])


def test_graph_json_keeps_its_shape(run):
    graph = json.loads(Path(run.path("05_group", "graph.json")).read_text(encoding="utf-8"))
    assert set(graph) == {"nodes", "levels"}


def test_explained_links_hold_every_group_together_and_all_groups_and_items_are_explained(run, ex):
    """Precomputed link explanations form a spanning forest of each group (the rest on request)."""
    graph = json.loads(Path(run.path("05_group", "graph.json")).read_text(encoding="utf-8"))
    for level, lv in graph["levels"].items():
        e = ex["levels"][level]
        linked = {(edge["a"], edge["b"]) for edge in lv["edges"] if edge["linked"]}
        explained = {tuple(k.split("|")) for k in e["links"]}
        assert explained <= linked | {(c["a"], c["b"]) for c in lv["cut_by_guard"]}
        for g in lv["groups"]:
            parent = {m: m for m in g["members"]}

            def find(x, parent=parent):
                while parent[x] != x:
                    x = parent[x]
                return x

            for a, b in explained:
                if a in parent and b in parent:
                    parent[find(a)] = find(b)
            assert len({find(m) for m in g["members"]}) == 1, f"group {g['id']} not spanned"
        assert set(e["groups"]) == {g["id"] for g in lv["groups"]}
        assert set(e["items"]) == {n["id"] for n in graph["nodes"]}


def test_decisive_is_counterfactual_and_faithful(corpus, ex):
    """Removing a decisive family must break the link; removing any other single family must not."""
    for key, link in ex["levels"]["campaign"]["links"].items():
        a, b = key.split("|")
        e = edge_at(corpus.items[a], corpus.items[b], "campaign", corpus)
        assert e.weight == link["weight"]
        dec = {p["family"] for p in link["decisive"]}
        for h in e.hits:
            if h.contribution <= 0:
                continue
            without = edge_at(corpus.items[a], corpus.items[b], "campaign", corpus, [x for x in e.hits if x is not h])
            assert (without.weight == 0) == (h.family in dec), (key, h.family)


def test_waterfall_sums_to_raw_weight(ex):
    for level in ex["levels"].values():
        for link in level["links"].values():
            assert abs(sum(s["delta"] for s in link["waterfall"]) - link["raw_weight"]) < 0.02, link["sentence"]


def test_link_sentence_separates_primary_and_corroborating(ex):
    link = ex["levels"]["campaign"]["links"]["campaign_a_v1|campaign_a_v2"]
    assert link["linked"] and link["strength"] in ("pewne", "mocne", "umiarkowane")
    corrob = [p for p in link["supporting"] if p["role"] == "corroborating"]
    assert any(
        p["family"] in ("ad_account", "operator_id") for p in corrob
    )  # operator tier: only corroborates at campaign level
    s = link["sentence"]
    assert "Potwierdzają:" in s
    head = s.split("Potwierdzają:")[0]
    assert "piksel" not in head


def test_values_carry_rarity_and_common_values_are_listed_apart(ex):
    link = ex["levels"]["campaign"]["links"]["campaign_a_v1|campaign_a_v2"]
    vals = [v for p in link["decisive"] + link["supporting"] for v in p["values"]]
    assert vals and all(v["rarity"].startswith("występuje w ") and not v["common"] for v in vals)
    assert link["ignored_common"] and all(v["common"] for v in link["ignored_common"])


def test_unrelated_page_explains_why_it_is_alone(ex):
    item = ex["levels"]["campaign"]["items"]["unrelated_page"]
    assert item["group"] is None
    assert "nie ma grupy" in item["sentence"]
    for n in item["nearest"]:
        assert n["status"] != "linked" and n["reason"]


def test_group_lists_common_denominators_and_nearest_outsider(ex):
    groups = ex["levels"]["campaign"]["groups"]
    g = next(g for g in groups.values() if "campaign_a_v1" in g["members"])
    assert g["common"] and all(v["members"] == g["size"] or v["members"] >= 2 for v in g["common"])
    assert any(v["type"] == "fb_pixel" for v in g["common"])
    assert g["spanning_links"] and len(g["spanning_links"]) == g["size"] - 1
    assert g["nearest_other"] is None or g["nearest_other"]["status"] != "linked"


def test_unlinked_pair_is_explained_on_demand(run, client):
    r = client.get(f"/api/runs/{run.id}/explain/link", params={"a": "campaign_a_v1", "b": "campaign_b_v1"}).json()
    assert r["linked"] is False and r["status"] != "linked" and r["reason"] and r["sentence"]
    assert client.get(f"/api/runs/{run.id}/explain/link", params={"a": "campaign_a_v1", "b": "nope"}).status_code == 404


def test_explain_endpoints(run, client):
    gid = client.get(f"/api/runs/{run.id}/campaigns").json()["groups"][0]["id"]
    g = client.get(f"/api/runs/{run.id}/explain/group/{gid}").json()
    assert g["id"] == gid and g["sentence"].startswith(f"Grupa {gid}")
    it = client.get(f"/api/runs/{run.id}/explain/item/campaign_a_v1").json()
    assert set(it["levels"]) == {"page", "campaign", "operator", "tooling"}
    one = client.get(f"/api/runs/{run.id}/explain/item/campaign_a_v1", params={"level": "campaign"}).json()
    assert one["group"] and one["links"]
    assert client.get(f"/api/runs/{run.id}/explain/group/X-999").status_code == 404


def test_assign_response_carries_explanation(run, client):
    page = os.path.join(FIXTURES, "campaign_b_v1", "page.html")
    res = client.post(
        f"/api/runs/{run.id}/assign", files=[("files", ("page.html", Path(page).read_bytes(), "text/html"))]
    ).json()
    x = res["levels"]["campaign"]["explanation"]
    assert x["decision"] == "attach" and x["group_id"] == res["levels"]["campaign"]["group_id"]
    assert x["sentence"].startswith("Przypisanie:") and x["best_link"]["linked"]


def test_report_is_polish_analyst_note(run):
    text = Path(run.path("06_report", "report.md")).read_text(encoding="utf-8")
    assert text.startswith("# Notatka analityczna")
    assert "Materiały bez kampanii" in text and "unrelated_page" in text


def test_strength_labels(corpus):
    x = Explainer(corpus)
    assert x.strength(0, [], "campaign") == "brak"
    assert x.strength(2.5, [], "campaign") == "pewne"
    assert x.strength(1.5, [], "campaign") == "mocne"
    assert x.strength(0.9, [], "campaign") == "umiarkowane"
