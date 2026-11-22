"""Linking rules taken over from duplicate detection: backed strong keys, value spread by
source, soft-twin text containment, group representative."""

from ftf.graph import Config, Corpus, Item, build_graph, edge_at, group_shape

CFG = "config/relations.toml"

LONG = (
    "Stworzyliśmy całkowicie bezpłatną platformę edukacyjną i tradingową aby realnie wspierać "
    "społeczność inwestorów dołącz do naszej społeczności i ucz się inwestowania w akcje za darmo "
    "podstawy inwestowania analiza techniczna czytaj trendy giełdowe w pięć sekund wyznaczaj poziomy "
    "wsparcia i oporu analizuj akcje w sześciu wymiarach i twórz jasny plan transakcyjny kurs online"
)


def ad(iid, page, domain=None, text="", offer=None, **extra):
    f = {"ad_library_page_id": {page}}
    if domain:
        f["page_domain"] = {domain}
        f["page_reg_domain"] = {domain}
    if offer:
        f["offer_name"] = {offer}
    for k, v in extra.items():
        f[k] = set(v)
    return Item(id=iid, parent=iid, title="", domain=domain, observed=None, features=f, text=text)


def test_strong_keys_alone_do_not_make_a_campaign():
    # one advertiser page and its brand domain, two different promotions, no shared content
    items = [
        ad("a", "p1", "brand.example", "spektakl pierwszy w krakowie bilety", "Brand"),
        ad("b", "p1", "brand.example", "zupełnie inny koncert w gdańsku zapisy", "Brand"),
    ]
    c = Corpus(items, Config.load(CFG))
    assert edge_at(c.items["a"], c.items["b"], "campaign", c).weight == 0
    assert edge_at(c.items["a"], c.items["b"], "operator", c).weight > 0


def test_content_backs_the_strong_key():
    items = [ad("a", "p1", "brand.example", LONG, "Brand"), ad("b", "p1", "brand.example", LONG, "Brand")]
    c = Corpus(items, Config.load(CFG))
    assert edge_at(c.items["a"], c.items["b"], "campaign", c).weight > 0


def test_a_prolific_campaign_does_not_make_its_own_domain_common():
    # 30 ads from two pages on one domain: two sources, so the domain stays rare
    items = [ad(f"x{i}", f"p{i % 2}", "temat.example", f"tekst {i}") for i in range(30)]
    # 30 ads from 30 pages on a shortener: many sources, common
    items += [ad(f"y{i}", f"q{i}", "short.example", f"inny {i}") for i in range(30)]
    c = Corpus(items, Config.load(CFG))
    assert not c.is_common("page_domain", "temat.example")
    assert c.is_common("page_domain", "short.example")


def test_soft_twin_text_with_a_paragraph_added():
    cfg = Config.load(CFG)
    extra = " ".join(f"dodatkowe zdanie numer {i} o promocji i warunkach udziału" for i in range(12))
    items = [
        Item(id="a", parent="a", title="", domain=None, observed=None, features={}, text=LONG),
        Item(id="b", parent="b", title="", domain=None, observed=None, features={}, text=LONG + " " + extra),
    ]
    c = Corpus(items, cfg)
    assert c.sim.containment("a", "b") == 1.0
    assert c.sim.text("a", "b") >= 0.99


def test_group_representative_is_the_best_connected_member():
    items = [
        ad("a", "p1", "d.example", LONG, "O"),
        ad("b", "p1", "d.example", LONG, "O"),
        ad("c", "p1", "d.example", LONG, "O"),
    ]
    c = Corpus(items, Config.load(CFG))
    g = build_graph(c, "campaign")
    members = sorted(next(m for m in g.groups if len(m) == 3))
    shape = group_shape(members, g.edges, c)
    assert shape["representative"] in members
    assert shape["weakest_link"] > 0


def test_duplicates_do_not_change_rarity():
    def page(iid, title, domain, tracker):
        f = {"page_domain": {domain}, "page_reg_domain": {domain}, "har_host": {tracker}}
        return Item(id=iid, parent=iid, title=title, domain=domain, observed=None, features=f, text="")

    base = [
        page("a", "Fakty dnia wiadomości", "one.example", "cdn.rare.example"),
        page("b", "Inna strona z ofertą", "two.example", "cdn.rare.example"),
        page("c", "Trzecia strona", "three.example", "other.example"),
    ]
    # five re-captures of page "a": same site, same title
    copies = [page(f"a{i}", "Fakty dnia wiadomości", "one.example", "cdn.rare.example") for i in range(5)]
    cfg = Config.load(CFG)
    alone, with_copies = Corpus(base, cfg), Corpus(base + copies, cfg)
    assert alone.rarity("har_host", "cdn.rare.example") == with_copies.rarity("har_host", "cdn.rare.example") > 0


def test_page_names_compare_in_compact_form():
    items = [ad("a", "p1", text="x"), ad("b", "p2", text="y")]
    items[0].features["ad_library_page_name"] = {"Piotr Kuczyński"}
    items[1].features["ad_library_page_name"] = {"Pio tr Kuczynski"}
    c = Corpus(items, Config.load(CFG))
    assert c.items["a"].features["ad_library_page_name"] == c.items["b"].features["ad_library_page_name"]


def test_light_polish_stemmer():
    from ftf.narrative import fold, stem

    assert stem(fold("inwestycja")) == stem(fold("inwestycjami")) == stem(fold("inwestycji"))
    assert stem("brzoski") == stem("brzoska")


def _shot(iid, display):
    """A screenshot record: only the domain read from under the ad creative."""
    return Item(
        id=iid, parent=iid, title="", domain=None, observed=None, features={"ad_display_domain": {display}}, text=""
    )


def _landing(iid, domain):
    f = {"page_domain": {domain}, "page_reg_domain": {domain}}
    return Item(id=iid, parent=iid, title="", domain=domain, observed=None, features=f, text="")


def test_domain_under_an_ad_meets_the_landing_domain():
    cfg = Config.load(CFG)
    items = [_shot("s", "zysk-alpha.example"), _landing("p1", "zysk-alpha.example"), _landing("p2", "inna.example")]
    c = Corpus(items, cfg)
    e = edge_at(c.items["s"], c.items["p1"], "campaign", c)
    assert e.weight > 0 and "claimed_domain" in e.families
    assert edge_at(c.items["s"], c.items["p2"], "campaign", c).weight == 0
    g = build_graph(c, "campaign")
    assert any({"s", "p1"} <= set(m) for m in g.groups)


def test_stand_in_does_not_double_count_a_shared_landing_domain():
    # both pages already share the domain as their own: shared_domain scores it, claimed_domain does not
    a, b = _landing("a", "d.example"), _landing("b", "d.example")
    a.features["ad_display_domain"] = {"d.example"}
    c = Corpus([a, b], Config.load(CFG))
    assert "claimed_domain" not in edge_at(c.items["a"], c.items["b"], "campaign", c).families


def test_caption_is_ignored_when_the_ad_knows_its_landing():
    # a library ad landing on its own domain but captioned with another (spoofed outlet)
    ad_item = _landing("ad", "scam.example")
    ad_item.features["ad_display_domain"] = {"news.example"}
    c = Corpus([ad_item, _landing("news", "news.example")], Config.load(CFG))
    assert "claimed_domain" not in edge_at(c.items["ad"], c.items["news"], "campaign", c).families
