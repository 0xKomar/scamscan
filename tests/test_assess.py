"""ftf.assess: new materials against an analysed base (synthetic fixtures only)."""

import csv
import json
import os
import shutil

import pytest

from ftf import assess

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "materials")


def _copy(names, dest, rename=None):
    os.makedirs(dest, exist_ok=True)
    for n in names:
        shutil.copytree(os.path.join(FIXTURES, n), os.path.join(dest, (rename or {}).get(n, n)))


@pytest.fixture(scope="module")
def raw_run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("assess")
    base, new, out = tmp / "base", tmp / "new", tmp / "out"
    _copy(["campaign_a_v1", "unrelated_page"], base)
    # a_v2: known campaign; b_v1 + b_v2: an unseen campaign; dup_a: exact duplicate of a base item
    _copy(["campaign_a_v2", "campaign_b_v1", "campaign_b_v2"], new)
    _copy(["campaign_a_v1"], new, {"campaign_a_v1": "dup_a"})
    os.makedirs(new / "empty")
    os.makedirs(new / "broken")
    (new / "broken" / "page.html").write_bytes(b"\x00\xff\xfe not a page")
    assess.main(["--base", str(base), "--new", str(new), "--out", str(out), "--no-video"])
    with open(out / "results.jsonl", encoding="utf-8") as fh:
        rows = {r["item"]: r for r in map(json.loads, fh)}
    return out, rows


def test_every_new_material_gets_a_row(raw_run):
    _, rows = raw_run
    assert set(rows) == {"campaign_a_v2", "campaign_b_v1", "campaign_b_v2", "dup_a", "empty", "broken"}
    assert all(r["decision"] in ("attach", "ambiguous", "new") for r in rows.values())
    assert all(r["explanation"] for r in rows.values())


def test_new_variant_of_known_campaign_attaches(raw_run):
    _, rows = raw_run
    r = rows["campaign_a_v2"]
    assert r["decision"] == "attach" and r["campaign_id"] == "solo:campaign_a_v1"
    assert r["score"] > 0 and r["evidence"] and "campaign_a_v1" in r["explanation"]


def test_unseen_campaign_is_new_and_proposed_as_one_group(raw_run):
    _, rows = raw_run
    b1, b2 = rows["campaign_b_v1"], rows["campaign_b_v2"]
    assert b1["decision"] == b2["decision"] == "new"
    assert b1["proposed_group"] and b1["proposed_group"] == b2["proposed_group"]
    assert "proponowaną nową kampanię" in b1["explanation"]
    assert rows["campaign_a_v2"].get("proposed_group") != b1["proposed_group"]


def test_duplicate_attaches_and_is_flagged(raw_run):
    _, rows = raw_run
    assert rows["dup_a"]["decision"] == "attach"
    assert rows["dup_a"]["duplicate_of"] == "campaign_a_v1"


def test_empty_and_unreadable_materials_come_back_new_with_a_note(raw_run):
    _, rows = raw_run
    for name in ("empty", "broken"):
        assert rows[name]["decision"] == "new"
        assert rows[name]["errors"]


def test_outputs_are_written(raw_run):
    out, rows = raw_run
    with open(out / "results.csv", encoding="utf-8") as fh:
        table = list(csv.DictReader(fh))
    assert {r["item"] for r in table} == set(rows)
    assert {"evidence_1", "proposed_group", "explanation", "runner_up"} <= set(table[0])
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "Materiały ocenione jako nowe" in summary and "campaign_b_v1" in summary
    assert (out / "base" / "graph.json").exists()


def test_feature_level_path_survives_a_corrupt_record(raw_run, tmp_path):
    out, _ = raw_run
    new = tmp_path / "newf"
    new.mkdir()
    shutil.copy(out / "new_features" / "campaign_b_v2.json", new / "campaign_b_v2.json")
    (new / "corrupt.json").write_text('{"id": "corrupt", "features": ', encoding="utf-8")
    res = assess.assess(str(tmp_path / "o"), base_features=str(out / "base_features"), new_features=str(new))
    rows = {r["item"]: r for r in res["rows"]}
    assert rows["corrupt"]["decision"] == "new" and "unreadable" in rows["corrupt"]["errors"]
    assert rows["campaign_b_v2"]["decision"] == "new"


def test_one_item_corpus_matches_make_corpus(raw_run, tmp_path):
    """The per-item corpus (enriched once, merged per item) equals ftf.run.make_corpus on base + that item."""
    from ftf.graph import Config
    from ftf.run import make_corpus

    out, _ = raw_run
    both = tmp_path / "both"
    both.mkdir()
    for d in ("_base", "_new"):
        for f in os.listdir(out / d):
            if f.endswith("campaign_b_v2.json") or d == "_base":
                shutil.copy(out / d / f, both / f)
    cfg = Config.load(assess.DEFAULT_CONFIG)
    base = assess.enriched_items(str(out / "_base"), cfg, None, None, False, False)
    new = [
        i for i in assess.enriched_items(str(out / "_new"), cfg, None, None, False, False) if "campaign_b_v2" in i.id
    ]
    fast = assess.corpus_of([*base, *new], cfg)
    ref = make_corpus(str(both), assess.DEFAULT_CONFIG)
    assert set(fast.items) == set(ref.items)
    for iid, it in ref.items.items():
        assert fast.items[iid].features == it.features, iid
    assert fast.df == ref.df


def test_decision_does_not_depend_on_the_size_of_the_new_set(raw_run, tmp_path):
    """Many copies of a variant arriving at once must not make its evidence 'common' and flip the decision."""
    out, _ = raw_run
    new = tmp_path / "many"
    new.mkdir()
    rec = json.loads((out / "new_features" / "campaign_a_v2.json").read_text(encoding="utf-8"))
    for k in range(12):
        (new / f"copy{k}.json").write_text(json.dumps(dict(rec, id=f"copy{k}", parent=f"copy{k}")), encoding="utf-8")
    one = tmp_path / "one"
    one.mkdir()
    shutil.copy(new / "copy0.json", one / "copy0.json")
    alone = assess.assess(str(tmp_path / "o1"), base_features=str(out / "base_features"), new_features=str(one))
    many = assess.assess(str(tmp_path / "o2"), base_features=str(out / "base_features"), new_features=str(new))
    ref = alone["rows"][0]
    assert ref["decision"] == "attach"
    assert len(many["rows"]) == 12
    for r in many["rows"]:
        assert (r["decision"], r["campaign_id"], r["score"]) == (ref["decision"], ref["campaign_id"], ref["score"])
    assert len(many["proposals"]["campaign"]) == 1  # the copies still come back together
