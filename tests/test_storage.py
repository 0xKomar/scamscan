"""Feature-record model and the database written by the pipeline (SQLite in a temp folder)."""

import os

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ftf import pipeline
from ftf.models.records import FeatureRecord, Source
from ftf.storage.sql import open_store

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "materials")


def test_record_requires_an_id():
    with pytest.raises(ValidationError):
        FeatureRecord.model_validate({"features": {"page_domain": ["a.example"]}})


def test_record_drops_empty_feature_types_and_keeps_source_specific_fields():
    rec = FeatureRecord.model_validate(
        {"id": "x_1", "features": {"page_domain": ["a.example"], "title": []}, "x": {"post_id": "1"}}
    )
    assert rec.features == {"page_domain": ["a.example"]}
    assert rec.model_extra["x"] == {"post_id": "1"}
    assert rec.source is Source.x_post


@pytest.mark.parametrize(
    "item_id,source",
    [
        ("fb_123", Source.meta_ad),
        ("x_9", Source.x_post),
        ("upload__ab", Source.upload),
        ("61/strona_1", Source.organizer),
    ],
)
def test_source_follows_the_item_id(item_id, source):
    assert FeatureRecord(id=item_id).source is source


def _run(tmp_path, db_url):
    run = pipeline.new_run(
        str(tmp_path / "runs"),
        dict(
            data=os.path.abspath(FIXTURES),
            features=None,
            rdap=None,
            config=pipeline.DEFAULT_CONFIG,
            state=str(tmp_path / "state.json"),
            no_video=True,
            jobs=2,
            database=db_url,
        ),
    )
    pipeline.execute(run)
    assert run.status == "done", [(s.name, s.error) for s in run.stages]
    return run


def test_pipeline_writes_materials_run_and_campaigns(tmp_path):
    url = f"sqlite:///{tmp_path / 'ftf.db'}"
    run = _run(tmp_path, url)
    store = open_store(url)
    materials = store.materials()
    assert len(materials) == 5 and {m.source for m in materials} == {Source.organizer}
    stored = store.get_run(run.id)
    assert stored is not None and stored.status == "done"
    campaigns = store.campaigns(run.id, "campaign")
    assert sorted(sorted(c.members) for c in campaigns) == [
        ["campaign_a_v1", "campaign_a_v2"],
        ["campaign_b_v1", "campaign_b_v2"],
    ]


def test_campaign_ids_stay_stable_across_runs_in_material_history(tmp_path):
    url = f"sqlite:///{tmp_path / 'ftf.db'}"
    first, second = _run(tmp_path, url), _run(tmp_path, url)
    history = open_store(url).material_history("campaign_a_v1", "campaign")
    assert [h.run_id for h in history] == [second.id, first.id]
    assert len({h.campaign_id for h in history}) == 1


def test_api_serves_material_history_from_the_database(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'ftf.db'}"
    run = _run(tmp_path, url)
    from ftf import api

    monkeypatch.setattr(api, "RUNS_DIR", os.path.dirname(run.dir))
    monkeypatch.setattr(api, "DATABASE_URL", url)
    body = TestClient(api.app).get("/api/materials/campaign_b_v2/history").json()
    assert body["material"]["source"] == "organizer"
    assert body["history"][0]["run_id"] == run.id and len(body["history"][0]["members"]) == 2
