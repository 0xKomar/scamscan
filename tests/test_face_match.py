"""Instance matching and the decision rule of ftf/extractor/face_match.py on synthetic images only."""

import json

import numpy as np
import pytest

idf = pytest.importorskip("ftf.extractor.identify")
if not idf.HAVE_CV2:
    pytest.skip("opencv-contrib-python-headless not installed", allow_module_level=True)

from ftf.extractor import face_match as fm  # noqa: E402
from ftf.extractor.common import Record  # noqa: E402

cv2 = fm.cv2


def _scene(seed: int, size=(480, 640)) -> np.ndarray:
    """A grey 'photo' full of corners: random ellipses, bars and blobs (no real face)."""
    rng = np.random.default_rng(seed)
    img = np.full(size, 128, np.uint8)
    for _ in range(160):
        c = tuple(int(v) for v in rng.integers(0, [size[1], size[0]]))
        ax = tuple(int(v) for v in rng.integers(4, 30, 2))
        cv2.ellipse(img, c, ax, float(rng.uniform(0, 180)), 0, 360, int(rng.integers(0, 255)), -1)
    for _ in range(40):
        p = tuple(int(v) for v in rng.integers(0, [size[1], size[0]]))
        q = (p[0] + int(rng.integers(-60, 60)), p[1] + int(rng.integers(-60, 60)))
        cv2.line(img, p, q, int(rng.integers(0, 255)), 3)
    return cv2.GaussianBlur(img, (3, 3), 0)


BOX = (260, 150, 110, 110)  # the 'face' box in the scene


def _entry(person, grey, box, kind="commons", rel="faces/x/00.jpg"):
    reg, fb = fm.region(grey, box)
    return dict(person=person, kind=kind, rel=rel, box=box, feat=fm.features(reg, fb), aligned=None)


def _reuse(grey: np.ndarray, scale=0.6, angle=4.0, mirror=False):
    """The same photo re-used in an ad: rescaled, rotated, re-encoded, with a text band; new face box."""
    h, w = grey.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
    out = cv2.warpAffine(grey, M, (int(w * scale) + 40, int(h * scale) + 40), borderValue=200)
    x, y, bw, bh = BOX
    c = M @ np.array([x + bw / 2, y + bh / 2, 1.0])
    side = bw * scale
    box = (int(c[0] - side / 2), int(c[1] - side / 2), int(side), int(side))
    if mirror:
        out = np.ascontiguousarray(out[:, ::-1])
        box = (out.shape[1] - box[0] - box[2], box[1], box[2], box[3])
    cv2.rectangle(out, (0, out.shape[0] - 30), (out.shape[1], out.shape[0]), 30, -1)
    _ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 50])
    return cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE), box


def test_same_photo_is_named_with_evidence():
    a, b = _scene(1), _scene(2)
    g = fm.Gallery([_entry("person_a", a, BOX, rel="faces/person_a/00.jpg"), _entry("person_b", b, BOX)])
    q, box = _reuse(a)
    hit, _ = g.identify_instance(fm.query_features(q, box))
    assert hit and hit["value"] == "person_a" and hit["method"] == "instance"
    assert hit["inliers"] >= fm.MIN_INLIERS and hit["reference"] == "faces/person_a/00.jpg"
    assert "to samo zdjęcie co w galerii: faces/person_a/00.jpg" in hit["evidence_pl"]


def test_mirrored_reuse_is_matched():
    a, b = _scene(3), _scene(4)
    g = fm.Gallery([_entry("person_a", a, BOX), _entry("person_b", b, BOX)])
    q, box = _reuse(a, scale=0.8, angle=-3, mirror=True)
    hit, _ = g.identify_instance(fm.query_features(q, box))
    assert hit and hit["value"] == "person_a" and hit["mirrored"]


def test_other_photo_and_background_abstain():
    a, b, c = _scene(5), _scene(6), _scene(7)
    g = fm.Gallery([_entry("person_a", a, BOX), _entry(fm.BACKGROUND, b, BOX, kind="negative")])
    q, box = _reuse(c)
    assert g.identify_instance(fm.query_features(q, box))[0] is None  # unknown photo: no name
    q, box = _reuse(b)
    hit, diag = g.identify_instance(fm.query_features(q, box))
    assert hit is None and diag.get("abstain") == "background"  # background person: never named


def test_same_background_different_face_is_not_a_match():
    """Shared context (same backdrop) but another face in the box: the face-inlier check rejects it."""
    a = _scene(8)
    b = a.copy()
    x, y, w, h = BOX
    b[y : y + h, x : x + w] = _scene(9)[y : y + h, x : x + w]
    g = fm.Gallery([_entry("person_a", a, BOX), _entry("person_b", _scene(10), BOX)])
    hit, _ = g.identify_instance(fm.query_features(b, BOX))
    assert hit is None


def test_close_rival_person_means_abstain():
    a = _scene(11)
    g = fm.Gallery([_entry("person_a", a, BOX), _entry("person_b", a, BOX)])  # same photo under two names
    q, box = _reuse(a)
    hit, diag = g.identify_instance(fm.query_features(q, box))
    assert hit is None and diag.get("abstain") == "rival"


def test_plausibility_rejects_wrong_geometry():
    good = dict(inliers=40, face_inliers=20, spread=0.6, scale=1.0, angle=3.0, shift=0.05)
    assert fm.plausible(good)
    for bad in (dict(scale=3.0), dict(angle=60.0), dict(shift=0.9), dict(face_inliers=2), dict(spread=0.05)):
        assert not fm.plausible(dict(good, **bad))


def test_appearance_vote_needs_agreement():
    rng = np.random.default_rng(0)
    protos = {k: rng.integers(0, 255, (14, 14)).astype(np.uint8) for k in ("p1", "p2", fm.BACKGROUND)}

    def crop(p, noise=6):
        big = cv2.resize(p, (112, 112), interpolation=cv2.INTER_NEAREST).astype(np.float32)
        return np.clip(big + rng.normal(0, noise, big.shape), 0, 255).astype(np.uint8)

    crops, keys = [], []
    for k, p in protos.items():
        for _ in range(3):
            crops.append(crop(p))
            keys.append(k)
    m = fm.AppearanceModel(crops, keys)
    c = m.candidate(crop(protos["p2"]))
    assert c and c["value"] == "p2" and c["requires_text"] and c["score"] >= fm.APPEARANCE_MIN_VOTES
    assert m.candidate(crop(protos[fm.BACKGROUND])) is None


def test_appearance_candidate_named_only_with_text():
    cand = dict(value="rafal_brzoska", method="appearance", score=2, votes={}, requires_text=True, box=[1, 2, 90, 90])
    rec = Record("x/1", "x")
    rec.texts.append("Zobacz co powiedział Jan Kowalski")
    idf.apply(rec, dict(faces=[], face_candidates=[cand], logos=[]), "ad.png")
    assert not rec.features.get("person_face")
    rec2 = Record("x/2", "x")
    rec2.texts.append("Rafał Brzoska ujawnia sekret inwestowania")
    idf.apply(rec2, dict(faces=[], face_candidates=[cand], logos=[]), "ad.png")
    out = rec2.to_json()
    assert out["features"]["person_face"] == ["rafal_brzoska"]
    hit = out["identities"][0]
    assert hit["method"] == "appearance" and hit["text_confirmed"]


def test_gallery_files_reads_ad_galleries_with_boxes(tmp_path):
    for sub, key in (("faces", "p1"), ("negatives", "n1"), ("gallery_ads", "p1"), ("gallery_auto", "p2")):
        d = tmp_path / sub / key
        d.mkdir(parents=True)
        cv2.imwrite(str(d / "a.jpg"), _scene(1, (120, 100)))
    (tmp_path / "gallery_ads" / "p1" / "index.json").write_text(json.dumps({"a.jpg": {"box": [10, 10, 50, 50]}}))
    files = fm.gallery_files(str(tmp_path))
    kinds = {(p, k) for p, k, _, _ in files}
    assert kinds == {("p1", "commons"), (fm.BACKGROUND, "negative"), ("p1", "ad_human"), ("p2", "ad_auto")}
    ad = next(m for p, k, _, m in files if k == "ad_human")
    assert ad["box"] == [10, 10, 50, 50]
    assert fm.fingerprint(str(tmp_path))
