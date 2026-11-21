from ftf.graph import LEVEL_RANK, Family


def test_family_weight_can_rise_from_a_higher_level():
    fam = Family(name="ad_page", tier="campaign", weight=0.5, kind="id",
                 level_weights=(("operator", 1.0),))
    assert fam.scale_at("page") == 1.0
    assert fam.scale_at("campaign") == 1.0
    assert fam.scale_at("operator") == 2.0
    assert fam.scale_at("tooling") == 2.0
    assert set(LEVEL_RANK) >= {"campaign", "operator"}


def test_ad_page_alone_links_operator_but_not_campaign():
    from ftf.graph import Config
    cfg = Config.load("config/relations.toml")
    fam = cfg.families["ad_page"]
    assert fam.weight < cfg.thresholds["campaign"]
    assert fam.weight * fam.scale_at("operator") >= cfg.thresholds["operator"]
