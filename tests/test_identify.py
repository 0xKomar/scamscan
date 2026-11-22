"""Face and logo identification on synthetic images only (no real faces or brand logos)."""

import os

import numpy as np
import pytest
from PIL import Image, ImageDraw

idf = pytest.importorskip("ftf.extractor.identify")
if not idf.HAVE_CV2:
    pytest.skip("opencv-contrib-python-headless not installed", allow_module_level=True)

from ftf.extractor.common import Record  # noqa: E402


def _logo(seed: int) -> Image.Image:
    """A made-up mark with plenty of corners: random polygons and bars."""
    rng = np.random.default_rng(seed)
    im = Image.new("RGB", (400, 160), "white")
    d = ImageDraw.Draw(im)
    for _ in range(14):
        pts = [tuple(int(v) for v in rng.integers(0, [400, 160])) for _ in range(4)]
        d.polygon(pts, fill=tuple(int(v) for v in rng.integers(0, 160, 3)))
    for i in range(6):
        x = 20 + 60 * i
        d.rectangle([x, 20 + 10 * (i % 3), x + 25, 140], outline="black", width=4)
    return im


def _background(seed: int, size=(900, 700)) -> Image.Image:
    rng = np.random.default_rng(seed)
    arr = rng.normal(150, 20, (size[1] // 10, size[0] // 10, 3)).clip(0, 255).astype(np.uint8)
    return Image.fromarray(arr).resize(size, Image.BILINEAR)


@pytest.fixture
def ref_dir(tmp_path, monkeypatch):
    for key, seed in (("brand_a", 1), ("brand_b", 2)):
        d = tmp_path / "logos" / key
        d.mkdir(parents=True)
        _logo(seed).save(d / "00.png")
    monkeypatch.setattr(idf, "REFERENCE_DIR", str(tmp_path))
    for f in (idf.reference_fingerprint, idf.face_model, idf.logo_model):
        f.cache_clear()
    yield tmp_path
    for f in (idf.reference_fingerprint, idf.face_model, idf.logo_model):
        f.cache_clear()


def test_logo_found_in_composite_and_not_in_background(ref_dir):
    bg = _background(5)
    canvas = bg.copy()
    canvas.paste(_logo(1).resize((260, 104)).rotate(4, expand=True, fillcolor="white"), (300, 250))
    found = idf.logo_model().find(idf.load_grey(canvas))
    assert [f["value"] for f in found] == ["brand_a"]
    assert found[0]["score"] >= idf.LOGO_MIN_INLIERS
    x, y, w, _h = found[0]["box"]
    assert 250 <= x <= 360 and 200 <= y <= 310 and 200 <= w <= 330
    assert idf.logo_model().find(idf.load_grey(bg)) == []


def test_inverted_logo_is_found(ref_dir):
    canvas = _background(6)
    inv = Image.fromarray(255 - np.asarray(_logo(2)))
    canvas.paste(inv.resize((300, 120)), (100, 400))
    assert [f["value"] for f in idf.logo_model().find(idf.load_grey(canvas))] == ["brand_b"]


def test_face_model_names_only_a_clear_match():
    rng = np.random.default_rng(0)
    protos = {k: rng.integers(0, 255, (16, 16)).astype(np.uint8) for k in ("p1", "p2", "p3")}

    def crop(proto, noise):
        big = np.kron(proto, np.ones((8, 8), np.uint8)).astype(np.float32)
        return np.clip(big + rng.normal(0, noise, big.shape), 0, 255).astype(np.uint8)

    crops, keys = [], []
    for k, p in protos.items():
        for _ in range(3):
            crops.append(crop(p, 8))
            keys.append(k)
    model = idf.FaceModel(crops, keys)
    hit = model.identify(crop(protos["p2"], 8), min_score=0.01, max_dist=1e9)
    assert hit and hit["value"] == "p2" and hit["score"] > 0 and hit["runner_up"] != "p2"
    stranger = rng.integers(0, 255, (128, 128)).astype(np.uint8)
    assert model.identify(stranger) is None


def test_apply_adds_features_and_explainable_hits():
    rec = Record("x/1", "x")
    idf.apply(
        rec,
        dict(
            faces=[dict(value="rafal_brzoska", score=0.11, distance=61.0, box=[1, 2, 90, 90])],
            logos=[dict(value="inpost", score=33, inlier_share=0.6, box=[0, 0, 50, 20])],
        ),
        "ad.png",
    )
    out = rec.to_json()
    assert out["features"]["person_face"] == ["rafal_brzoska"]
    assert out["features"]["brand_logo"] == ["inpost"]
    face = next(h for h in out["identities"] if h["kind"] == "face")
    assert face["source"] == "ad.png" and face["score"] == 0.11


def test_no_reference_base_means_no_op(tmp_path, monkeypatch):
    monkeypatch.setattr(idf, "REFERENCE_DIR", str(tmp_path))
    idf.reference_fingerprint.cache_clear()
    try:
        assert not idf.available()
        rec = Record("x/1", "x")
        idf.image_identities(rec, os.devnull, "none.png", str(tmp_path / "cache"))
        assert not rec.features
    finally:
        idf.reference_fingerprint.cache_clear()
