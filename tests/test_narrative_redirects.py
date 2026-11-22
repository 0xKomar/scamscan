"""Narrative layer (people, brands, category, techniques) and HAR redirect chains."""

from ftf.extractor.common import Record
from ftf.extractor.har import Har, redirect_features
from ftf.narrative import narrative_features


def test_narrative_layer_reads_people_brands_category_and_techniques():
    f = narrative_features(
        "Wiadomości — Gazeta.pl",
        "Rafał Brzoska ujawnia: platforma inwestycyjna daje zysk 4000 zł tygodniowo. "
        "Oferta tylko dziś, zostało 17 miejsc. Lekarze tego nie chcą.",
    )
    assert f["person_ref"] == {"rafal_brzoska"}
    assert "gazeta_pl" in f["brand_impersonated"]
    assert "investment" in f["scam_category"]
    assert {"urgency", "guaranteed_gain"} <= f["persuasion_technique"]


def test_one_stray_word_is_not_a_category():
    assert "scam_category" not in narrative_features("Przepisy", "Pierogi ruskie, a do tego zysk smaku.")


def test_redirect_hosts_and_pattern_come_from_3xx_responses():
    har = Har(
        path="x.har",
        rel="x.har",
        filed_under="1",
        creator=None,
        page_url="https://land.example/",
        doc_hosts=set(),
        replay=False,
        started=None,
        hosts={},
        bodies=[],
        redirects=[(302, "trk.example", "land.example"), (301, "land.example", "land.example")],
    )
    rec = Record("1", "1")
    redirect_features(rec, har, {"land.example"})
    assert rec.features["redirect_host"] == {"trk.example", "land.example"}
    assert rec.features["redirect_chain"] == {"302 3p>1p | 301 1p>1p"}
