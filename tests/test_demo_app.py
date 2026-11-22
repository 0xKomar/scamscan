"""Smoke test of the Streamlit demo (app/): the modules import and the pure helpers behave.

The Streamlit part is skipped when the `demo` extra is not installed.
"""

import os
import sys

import pytest

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
sys.path.insert(0, APP)


def test_api_client_imports_and_helpers():
    import api_client

    assert set(api_client.LEVELS) == {"page", "campaign", "operator", "tooling"}
    assert api_client.STAGES == ["ingest", "extract", "enrich", "link", "group", "report"]
    rows = api_client.waterfall_rows(
        [
            dict(kind="primary", label="a", delta=0.9),
            dict(kind="corroboration_unused", label="b", delta=0.2),
            dict(kind="conflict", label="c", delta=-0.4),
        ]
    )
    assert [(r["start"], r["end"]) for r in rows] == [(0.0, 0.9), (0.9, 1.1), (0.5, 0.9)]
    log = "x\n## New ads attached to existing campaigns (1)\n- C-1\n## New campaigns formed (0)\nFollow-up advertiser pages: 3"
    assert api_client.attached_section(log).startswith("## New ads attached")
    assert "Follow-up" not in api_client.attached_section(log)


def test_api_client_reports_unreachable_api_in_polish():
    import api_client

    api = api_client.Api("http://127.0.0.1:9", timeout=2)
    with pytest.raises(api_client.ApiError, match="Brak połączenia"):
        api.health()


def test_graph_view_builds_page():
    import graph_view

    g = {
        "nodes": [
            {"id": "a", "label": "A", "domain": "a.example", "group": "C-001"},
            {"id": "b", "label": "B", "domain": "b.example", "group": "C-001"},
            {"id": "c", "label": "C", "domain": None, "group": None},
        ],
        "edges": [
            {"source": "a", "target": "b", "weight": 1.5, "linked": True, "conflict": 0, "families": ["shared_domain"]}
        ],
    }
    els = graph_view.elements(g)
    assert len(els) == 4
    html = graph_view.page(g, hide_singletons=True)
    assert "cytoscape" in html and '"id": "c"' not in html


def test_streamlit_app_imports():
    pytest.importorskip("streamlit")
    import streamlit_app

    assert callable(streamlit_app.main)
    assert list(streamlit_app.PAGES) == streamlit_app.SECTIONS
