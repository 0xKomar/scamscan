"""API input handling: upload names, run defaults, group shape of older graphs."""

from __future__ import annotations

from ftf.api import RunRequest, _group_shape, _safe_part


def test_long_upload_names_keep_their_extension() -> None:
    name = "«Wiem, kto strzelał»_ zamach na Rafała Brzoskę, założyciela InPostu — Gazeta.pl i jeszcze więcej.html"
    out = _safe_part(name)
    assert len(out) <= 80 and out.endswith(".html")


def test_double_suffix_of_saved_pages_is_kept() -> None:
    out = _safe_part("x" * 120 + ".html.pobrane")
    assert len(out) <= 80 and out.endswith(".html.pobrane")


def test_short_names_are_only_sanitised() -> None:
    assert _safe_part("page.html") == "page.html"
    assert _safe_part("../") == "_"


def test_runs_use_the_rdap_cache_by_default_and_nothing_remote() -> None:
    req = RunRequest()
    assert req.rdap_offline and not req.rdap_live


def test_group_shape_is_recomputed_for_graphs_without_it() -> None:
    gr = {"id": "C-1", "members": ["a", "b", "c"]}
    edges = [
        {"a": "a", "b": "b", "weight": 2.0, "linked": True},
        {"a": "b", "b": "c", "weight": 1.0, "linked": True},
        {"a": "a", "b": "c", "weight": 0.5, "linked": False},
    ]
    assert _group_shape(gr, edges) == {"representative": "b", "weakest_link": 1.0}
    stored = dict(gr, representative="a", weakest_link=0.9)
    assert _group_shape(stored, edges) == {"representative": "a", "weakest_link": 0.9}


def test_labels_endpoint_returns_polish_names() -> None:
    from fastapi.testclient import TestClient

    from ftf import api

    body = TestClient(api.app).get("/api/labels").json()
    assert {"levels", "families", "features"} <= set(body)
    assert body["families"]["shared_domain"]["label"]
