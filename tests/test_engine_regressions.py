"""Engine regressions found in review: visual cluster labels and the reason a link was cut."""

from __future__ import annotations

from ftf.engine.config import Config
from ftf.engine.corpus import Corpus
from ftf.engine.grouping import apply_chaining_guard, louvain, split_communities
from ftf.engine.items import Item, merge_visual_hashes
from ftf.explain import Explainer
from ftf.models.records import VisualHash

CFG = "config/relations.toml"
FRAME = "f0f0f0f00f0f0f0f"


def _item(iid: str, **kw) -> Item:
    return Item(id=iid, parent=iid, title="", domain=None, observed=None, features=kw.pop("features", {}), **kw)


def test_video_frame_hash_matches_whether_stored_as_visual_hashes_or_as_a_feature() -> None:
    with_hashes = _item("a", visual_hashes=[VisualHash(kind="video_frame", phash=FRAME)])
    feature_only = _item("b", features={"video_frame_phash": {FRAME}})
    merge_visual_hashes([with_hashes, feature_only], max_distance=6)
    va = with_hashes.features.get("visual_phash", set())
    vb = feature_only.features.get("visual_phash", set())
    assert va and va == vb, (va, vb)


def _edge(a: str, b: str, w: float):
    from ftf.engine.evidence import Edge

    return Edge(a, b, "campaign", w, w, 0.0, 0.0, 0.0, ["x"], [])


def test_cut_reason_says_which_rule_cut_the_link() -> None:
    tri = [_edge("a", "b", 2), _edge("b", "c", 2), _edge("a", "c", 2)]
    tri2 = [_edge("d", "e", 2), _edge("e", "f", 2), _edge("d", "f", 2)]
    bridge = _edge("c", "d", 0.9)
    edges = [*tri, *tri2, bridge]
    ids = list("abcdef")
    assert apply_chaining_guard(ids, edges, 1.5) == [bridge] and bridge.cut_reason == "bridge"
    # two dense parts held by two weak links: no bridge, but the community split cuts both
    edges2 = [*(_edge(e.a, e.b, 2) for e in tri + tri2), _edge("c", "d", 0.3), _edge("b", "e", 0.3)]
    assert apply_chaining_guard(ids, edges2, 1.5) == []
    cut = split_communities(ids, edges2, 0.1)
    assert {(e.a, e.b) for e in cut} == {("c", "d"), ("b", "e")}
    assert all(e.cut_reason == "community" for e in cut)


def test_louvain_keeps_a_clique_whole() -> None:
    assert louvain(list("abc"), [("a", "b", 1), ("b", "c", 1), ("a", "c", 1)], 0.1) == [{"a", "b", "c"}]


def test_community_cut_has_its_own_explanation() -> None:
    items = [_item(i, features={"page_domain": {f"{i}.example"}}) for i in "ab"]
    corpus = Corpus(items, Config.load(CFG))
    edge = _edge("a", "b", 2.0)
    edge.cut, edge.cut_reason = True, "community"
    ex = Explainer(corpus).link("a", "b", "campaign", edge)
    assert ex["status"] == "cut_by_community"
    assert "społeczności" in ex["reason"]
