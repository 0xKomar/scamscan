"""Who and which brand appears in an image: faces and logos matched against a small reference base.

Classical computer vision only (OpenCV, no neural network):

  person_face   ftf/extractor/face_match.py: instance matching first (is this the same press photo or
                interview frame as one in the gallery? Haar faces, SIFT on the head-and-shoulders
                region, ratio test, RANSAC similarity), and a weak appearance vote (LBPH, Fisherfaces,
                HOG + nearest neighbour on eye-aligned faces) that names a person only when the text or
                OCR of the same material names that person too. Otherwise: no name.
                FaceModel below (LBPH alone) is the earlier matcher, kept for the eval scripts.
  brand_logo    SIFT keypoints of the reference logos (plain and inverted, for white-on-colour
                versions), Lowe ratio test against all logos at once, RANSAC homography per logo,
                and a sanity check of the projected logo (convex, not degenerate, big enough).

The reference base ships in reference/ (licences: reference/ATTRIBUTION.md); a local rebuild by
scripts/build_reference.py into data/reference/ takes precedence, FTF_REFERENCE_DIR over both:
  faces/<person key>/*.jpg   1-6 freely licensed photos per person (Wikimedia Commons)
  negatives/<key>/*.jpg      other public people: the background class (open-set rejection)
  logos/<brand key>/*.png    rasterised logos
  manifest.json              source URL, author and licence of every file
Keys are the same as in config/narrative_pl.toml ([persons], [brands]), so `person_face` and
`brand_logo` values line up with the text-based `person_ref` and `brand_impersonated`.

Without OpenCV contrib (cv2.face) or without a reference base the module does nothing.
Everything runs locally.
Face hits carry their evidence (method, inliers, gallery file) so an explanation can say
"to samo zdjęcie co w galerii: faces/rafal_brzoska/01.jpg, 54 dopasowane punkty".
"""

from __future__ import annotations

import functools
import hashlib
import os
import subprocess
import threading

import numpy as np

try:
    import cv2

    HAVE_CV2 = hasattr(cv2, "face") and hasattr(cv2, "CascadeClassifier")
except ImportError:  # optional dependency (opencv-contrib-python-headless)
    cv2 = None
    HAVE_CV2 = False

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# FTF_REFERENCE_DIR, else a locally rebuilt base (data/reference, scripts/build_reference.py), else the base
# shipped in the repository (reference/: Wikimedia Commons files, licences in reference/ATTRIBUTION.md)
_LOCAL_REFERENCE = os.path.join(HERE, "data", "reference")
REFERENCE_DIR = os.environ.get("FTF_REFERENCE_DIR") or (
    _LOCAL_REFERENCE if os.path.isdir(os.path.join(_LOCAL_REFERENCE, "faces")) else os.path.join(HERE, "reference")
)

VERSION = 3
FACE_SIZE = 112
EYE_DIST = 0.5  # eye distance / crop width after alignment
EYE_Y = 0.35  # eye height / crop height after alignment
FACE_MIN_SIDE = 64  # px of the detected face box in the image as analysed
MAX_SIDE = 1600  # images are scaled down to this longer side before analysis
# LBPH: radius 2, 8 neighbours, 7x7 grid (chosen by leave-one-out rank-1 on the reference base).
# LBPH chi-square distances depend on image quality, so the decision is relative: the face must be
# clearly nearer one person than any other. score = 1 - d(best person) / d(second person), 0 = tie.
# Thresholds from eval/identify_eval.py (no wrong name and no negative face named on the reference).
FACE_MIN_SCORE = 0.08
BACKGROUND = "_other"  # label of the background faces (never reported)
FACE_MAX_DIST = 65.0  # and the best distance itself must be small (other people sit at ~72, same person ~66)
LOGO_WIDTH = 400
LOGO_RATIO = 0.75
LOGO_MIN_INLIERS = 12
LOGO_MIN_INLIER_SHARE = 0.35
LOGO_MIN_BOX = 28  # px, shorter side of the projected logo in the query image
VIDEO_FRAMES = 12  # frames sampled per video for identification
VIDEO_WIDTH = 960  # those frames are scaled down to at most this width

_tls = threading.local()
_lock = threading.Lock()
_build_lock = threading.RLock()  # reference models are built once, not by every worker thread at once


def available() -> bool:
    return HAVE_CV2 and bool(reference_fingerprint())


# ---------------------------------------------------------------- reference base


def _files(sub: str) -> list[tuple[str, str]]:
    """(key, path) of the reference images under data/reference/<sub>/<key>/."""
    root = os.path.join(REFERENCE_DIR, sub)
    out = []
    if not os.path.isdir(root):
        return out
    for key in sorted(os.listdir(root)):
        d = os.path.join(root, key)
        if os.path.isdir(d):
            out += [
                (key, os.path.join(d, f))
                for f in sorted(os.listdir(d))
                if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            ]
    return out


@functools.lru_cache(maxsize=1)
def reference_fingerprint() -> str:
    """Hash of the reference file list, sizes and the matcher version (part of the cache key)."""
    files = _files("faces") + _files("logos")
    if not files:
        return ""
    from ftf.extractor import face_match

    h = hashlib.sha256(f"v{VERSION}/{face_match.fingerprint(REFERENCE_DIR)}".encode())
    for key, path in files:
        h.update(f"{key}/{os.path.basename(path)}:{os.path.getsize(path)}".encode())
    return h.hexdigest()[:12]


def _cascade(name: str):
    cache = getattr(_tls, "cascades", None)
    if cache is None:
        cache = _tls.cascades = {}
    if name not in cache:
        cache[name] = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, name))
    return cache[name]


def load_grey(src) -> np.ndarray:
    """Grey uint8 array of an image path, bytes, PIL image or array, scaled to at most MAX_SIDE."""
    if isinstance(src, np.ndarray):
        g = src if src.ndim == 2 else cv2.cvtColor(src, cv2.COLOR_RGB2GRAY)
    else:
        from ftf.extractor import images

        im = src if hasattr(src, "convert") else images.load_image(src)
        g = np.asarray(images.to_rgb(im).convert("L"))
    s = MAX_SIDE / max(g.shape)
    if s < 1:
        g = cv2.resize(g, (round(g.shape[1] * s), round(g.shape[0] * s)), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(g)


# ---------------------------------------------------------------- faces


def detect_faces(grey: np.ndarray, min_side: int = FACE_MIN_SIDE, require_eyes: bool = False) -> list[dict]:
    """Aligned face crops: dict(box=(x, y, w, h), crop=128x128 uint8, eyes=bool). Crops are aligned on the
    eye pair the eye cascades find in the upper part of the box, else on the usual eye positions of a
    Haar face box; require_eyes drops boxes without an eye pair."""
    eq = cv2.equalizeHist(grey)
    boxes = _cascade("haarcascade_frontalface_alt2.xml").detectMultiScale(
        eq, scaleFactor=1.1, minNeighbors=5, minSize=(min_side, min_side)
    )
    out = []
    for x, y, w, h in boxes if len(boxes) else []:
        eyes = find_eyes(eq[y : y + h, x : x + w])
        if eyes is None:
            if require_eyes:
                continue
            eyes = (DEFAULT_EYES[0] * w, DEFAULT_EYES[1] * h), ((1 - DEFAULT_EYES[0]) * w, DEFAULT_EYES[1] * h)
            found = False
        else:
            found = True
        (le, ri) = eyes
        crop = align(grey, (x, y, w, h), (x + le[0], y + le[1]), (x + ri[0], y + ri[1]))
        out.append(dict(box=(int(x), int(y), int(w), int(h)), crop=crop, eyes=found))
    return out


EYE_SCALE = 160  # face crops are scaled to this width before eye detection (eye cascade window: 20 px)
DEFAULT_EYES = (0.31, 0.39)  # eye centres relative to a Haar frontal-face box when no eye pair is found


def find_eyes(face: np.ndarray):
    """(left, right) eye centres in face-box pixels, or None when no plausible pair is found."""
    h, w = face.shape
    s = EYE_SCALE / w
    big = cv2.resize(face, (EYE_SCALE, round(h * s)), interpolation=cv2.INTER_LINEAR)
    top = big[: big.shape[0] * 3 // 5]
    for name in ("haarcascade_eye.xml", "haarcascade_eye_tree_eyeglasses.xml"):
        eyes = _cascade(name).detectMultiScale(
            top, scaleFactor=1.05, minNeighbors=3, minSize=(18, 18), maxSize=(60, 60)
        )
        cents = [(ex + ew / 2, ey + eh / 2) for ex, ey, ew, eh in eyes]
        best = None
        for i, a in enumerate(cents):
            for b in cents[i + 1 :]:
                le, ri = sorted((a, b))
                dx, dy = ri[0] - le[0], abs(ri[1] - le[1])
                if (
                    0.25 * EYE_SCALE <= dx <= 0.6 * EYE_SCALE
                    and dy <= 0.12 * EYE_SCALE
                    and le[0] < EYE_SCALE / 2 < ri[0]
                ):
                    sym = abs((le[0] + ri[0]) / 2 - EYE_SCALE / 2)
                    if best is None or sym < best[0]:
                        best = (sym, le, ri)
        if best:
            _, le, ri = best
            return (le[0] / s, le[1] / s), (ri[0] / s, ri[1] / s)
    return None


def align(grey: np.ndarray, box, left_eye, right_eye) -> np.ndarray:
    """Rotate so the eyes are level, scale so the eye distance is EYE_DIST of the crop, eyes at EYE_Y height."""
    (lx, ly), (rx, ry) = left_eye, right_eye
    angle = np.degrees(np.arctan2(ry - ly, rx - lx))
    dist = max(np.hypot(rx - lx, ry - ly), 1.0)
    scale = EYE_DIST * FACE_SIZE / dist
    cx, cy = (lx + rx) / 2, (ly + ry) / 2
    m = cv2.getRotationMatrix2D((float(cx), float(cy)), float(angle), float(scale))
    m[0, 2] += FACE_SIZE / 2 - cx
    m[1, 2] += EYE_Y * FACE_SIZE - cy
    crop = cv2.warpAffine(grey, m, (FACE_SIZE, FACE_SIZE), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(crop)


def reference_face(path: str) -> np.ndarray | None:
    """The single largest aligned face of a reference photo (None when no face passes the checks)."""
    faces = detect_faces(load_grey(path), min_side=48)
    if not faces:
        return None
    return max(faces, key=lambda f: f["box"][2])["crop"]


class FaceModel:
    """LBPH over reference crops (plus mirrored copies); identify() returns the best person with margin."""

    def __init__(self, crops: list[np.ndarray], keys: list[str]):
        self.names = sorted(set(keys))
        labels = [self.names.index(k) for k in keys]
        imgs = list(crops) + [np.ascontiguousarray(c[:, ::-1]) for c in crops]
        self.model = cv2.face.LBPHFaceRecognizer_create(radius=2, neighbors=8, grid_x=7, grid_y=7)
        self.model.train(imgs, np.array(labels + labels, dtype=np.int32))

    def distances(self, crop: np.ndarray) -> dict[str, float]:
        """Smallest distance to each person."""
        coll = cv2.face.StandardCollector_create()
        with _lock:
            self.model.predict_collect(crop, coll)
        best: dict[str, float] = {}
        for label, dist in coll.getResults(sorted=True):
            name = self.names[label]
            best[name] = min(best.get(name, 1e9), float(dist))
        return best

    def identify(
        self, crop: np.ndarray, min_score: float = FACE_MIN_SCORE, max_dist: float = FACE_MAX_DIST
    ) -> dict | None:
        d = self.distances(crop)
        if len(d) < 2:
            return None
        (name, d1), (second, d2) = sorted(d.items(), key=lambda kv: kv[1])[:2]
        score = 1 - d1 / d2 if d2 > 0 else 0.0
        res = dict(
            value=name, score=round(score, 3), distance=round(d1, 1), runner_up=second, runner_up_distance=round(d2, 1)
        )
        return res if name != BACKGROUND and score >= min_score and d1 <= max_dist else None


def face_model() -> FaceModel | None:
    with _build_lock:
        return _face_model()


@functools.lru_cache(maxsize=1)
def _face_model() -> FaceModel | None:
    """LBPH over the reference people plus a background class of other public people
    (data/reference/negatives/): a face nearest to the background is not named, and a reference
    person must also beat the background by the score margin (open-set rejection)."""
    crops, keys = [], []
    for sub in ("faces", "negatives"):
        for key, path in _files(sub):
            try:
                crop = reference_face(path)
            except Exception:  # noqa: BLE001 - an unreadable reference photo is skipped
                crop = None
            if crop is not None:
                crops.append(crop)
                keys.append(key if sub == "faces" else BACKGROUND)
    return FaceModel(crops, keys) if len(set(keys) - {BACKGROUND}) >= 2 else None


face_model.cache_clear = _face_model.cache_clear  # type: ignore[attr-defined]


# ---------------------------------------------------------------- logos


def _sift():
    if getattr(_tls, "sift", None) is None:
        _tls.sift = cv2.SIFT_create(nfeatures=4000)
    return _tls.sift


def logo_grey(path: str) -> np.ndarray:
    """Reference logo on white (transparency flattened), LOGO_WIDTH wide."""
    from PIL import Image

    im = Image.open(path)
    im.load()
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im)
    g = np.asarray(im.convert("L"))
    s = LOGO_WIDTH / g.shape[1]
    return cv2.resize(g, (LOGO_WIDTH, max(8, round(g.shape[0] * s))), interpolation=cv2.INTER_AREA)


class LogoModel:
    """SIFT descriptors of all reference logos (and their inverted versions) in one matrix."""

    def __init__(self, logos: list[tuple[str, np.ndarray]]):
        self.variants, descs, owners = [], [], []
        sift = _sift()
        for key, g in logos:
            for img in (g, 255 - g):
                padded = cv2.copyMakeBorder(img, 20, 20, 20, 20, cv2.BORDER_REPLICATE)
                kps, des = sift.detectAndCompute(padded, None)
                if des is None or len(kps) < 8:
                    continue
                pts = np.float32([k.pt for k in kps]) - 20
                self.variants.append(dict(key=key, pts=pts, shape=img.shape))
                descs.append(des)
                owners.append(np.full(len(kps), len(self.variants) - 1))
        self.des = np.vstack(descs) if descs else np.zeros((0, 128), np.float32)
        self.owner = np.concatenate(owners) if owners else np.zeros(0, int)
        self.offset = (
            np.concatenate([[0], np.cumsum([len(v["pts"]) for v in self.variants])])[:-1].astype(int)
            if self.variants
            else np.zeros(0, int)
        )
        self.matcher = cv2.BFMatcher(cv2.NORM_L2)

    def find(self, grey: np.ndarray, min_inliers: int = LOGO_MIN_INLIERS) -> list[dict]:
        if not self.variants:
            return []
        kps, des = _sift().detectAndCompute(grey, None)
        if des is None or len(kps) < min_inliers:
            return []
        pairs = self.matcher.knnMatch(des, self.des, k=2)
        per_variant: dict[int, list[tuple[int, int]]] = {}
        for p in pairs:
            if len(p) == 2 and p[0].distance < LOGO_RATIO * p[1].distance:
                v = int(self.owner[p[0].trainIdx])
                per_variant.setdefault(v, []).append((p[0].queryIdx, p[0].trainIdx))
        best: dict[str, dict] = {}
        for v, matches in per_variant.items():
            if len(matches) < min_inliers:
                continue
            var = self.variants[v]
            # one query keypoint per reference keypoint and vice versa
            matches = list({t: q for q, t in matches}.items())
            src = np.float32([var["pts"][t - self.offset[v]] for t, _ in matches])
            dst = np.float32([kps[q].pt for _, q in matches])
            res = _verify(src, dst, var["shape"], min_inliers)
            if res and res["score"] > best.get(var["key"], {}).get("score", 0):
                best[var["key"]] = dict(value=var["key"], **res)
        return sorted(best.values(), key=lambda r: -r["score"])


def _verify(src: np.ndarray, dst: np.ndarray, shape, min_inliers: int) -> dict | None:
    """RANSAC homography from reference to query; the projected logo must be a plausible, near-affine quad."""
    if len(src) < max(min_inliers, 4):
        return None
    H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    if H is None:
        return None
    inl = int(mask.sum())
    if inl < min_inliers or inl / len(src) < LOGO_MIN_INLIER_SHARE:
        return None
    h, w = shape
    corners = cv2.perspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2), H).reshape(4, 2)
    if not cv2.isContourConvex(corners.astype(np.float32)):
        return None
    a = H[:2, :2] / H[2, 2]
    sv = np.linalg.svd(a, compute_uv=False)
    if np.linalg.det(a) <= 0 or sv[1] < 1e-6 or sv[0] / sv[1] > 2.5 or np.abs(H[2, :2]).max() > 0.002:
        return None
    x0, y0 = corners.min(0)
    x1, y1 = corners.max(0)
    if min(x1 - x0, y1 - y0) < LOGO_MIN_BOX:
        return None
    # inliers must cover the logo, not one letter of it
    used = src[mask.ravel() == 1]
    if np.ptp(used[:, 0]) < 0.35 * w:
        return None
    return dict(score=inl, inlier_share=round(inl / len(src), 2), box=[int(x0), int(y0), int(x1 - x0), int(y1 - y0)])


def logo_model() -> LogoModel | None:
    with _build_lock:
        return _logo_model()


@functools.lru_cache(maxsize=1)
def _logo_model() -> LogoModel | None:
    logos = []
    for key, path in _files("logos"):
        try:
            logos.append((key, logo_grey(path)))
        except Exception:  # noqa: BLE001, S112 - an unreadable reference logo is skipped
            continue
    return LogoModel(logos) if logos else None


logo_model.cache_clear = _logo_model.cache_clear  # type: ignore[attr-defined]


# ---------------------------------------------------------------- analyses


def analyse_grey(grey: np.ndarray) -> dict:
    """Faces and logos found in one grey image (JSON-ready). faces: named (instance match);
    face_candidates: appearance votes that apply() names only when the text names the same person."""
    from ftf.extractor import face_match

    faces, cands = face_match.analyse_faces(grey)
    lm = logo_model()
    logos = lm.find(grey) if lm else []
    return dict(faces=faces, face_candidates=cands, logos=logos)


def analyse_image(src) -> dict:
    g = load_grey(src)
    return dict(analyse_grey(g), size=[int(g.shape[1]), int(g.shape[0])])


def video_frames(path: str, n: int = VIDEO_FRAMES, width: int = VIDEO_WIDTH) -> list[np.ndarray]:
    """n grey frames spread evenly over the video (decoded through a pipe, never written to disk)."""
    from ftf.extractor import video

    pre = video.take_side(path, n, width)  # decoded together with the video analysis (media.video_features)
    if pre is not None:
        return [np.ascontiguousarray(f) for f in pre]
    duration = float((video.probe(path).get("format") or {}).get("duration") or 0)
    fps = n / duration if duration > 0 else 1.0
    r = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            path,
            "-an",
            "-sn",
            "-vf",
            f"fps={fps:.5f},scale=w='min({width},iw)':h=-2,format=gray",
            "-frames:v",
            str(n),
            "-f",
            "image2pipe",
            "-c:v",
            "pgm",
            "-",
        ],
        capture_output=True,
        timeout=600,
    )
    return [np.ascontiguousarray(f) for f in video._read_pgm_stream(r.stdout)]


def analyse_video(path: str, frames: list[np.ndarray] | None = None) -> dict:
    """Identities over sampled frames (video_frames unless given): per value the best hit and the number
    of frames it was seen in."""
    faces: dict[str, dict] = {}
    cands: dict[str, dict] = {}
    logos: dict[str, dict] = {}
    frames = video_frames(path) if frames is None else [np.ascontiguousarray(f) for f in frames]
    for i, g in enumerate(frames):
        res = analyse_grey(g)
        for bucket, hits in ((faces, res["faces"]), (cands, res["face_candidates"]), (logos, res["logos"])):
            for h in hits:
                prev = bucket.get(h["value"])
                n = prev["frames"] + 1 if prev else 1
                if not prev or h["score"] > prev["score"]:
                    bucket[h["value"]] = dict(h, frame=i)
                bucket[h["value"]]["frames"] = n
    return dict(
        faces=list(faces.values()),
        face_candidates=list(cands.values()),
        logos=list(logos.values()),
        n_frames=len(frames),
    )


# ---------------------------------------------------------------- applying results to a record


def claimed_persons(rec) -> set[str]:
    """person_ref of a record so far (title, visible text, OCR): the persons the material names."""
    from ftf import narrative

    text = "\n".join([*getattr(rec, "texts", []), *getattr(rec, "ocr", [])])
    return set(narrative.narrative_features(rec.info.get("title") or "", text).get("person_ref", set()))


def apply(rec, res: dict, source: str) -> None:
    """Add person_face / brand_logo features and the hits (evidence, box, source file) to rec.info["identities"].
    An appearance candidate becomes person_face only when the material's text names the same person."""
    for kind, ftype, bucket in (("face", "person_face", "faces"), ("logo", "brand_logo", "logos")):
        for h in res.get(bucket) or []:
            rec.add(ftype, h["value"])
            rec.info.setdefault("identities", []).append(dict(kind=kind, feature=ftype, source=source, **h))
    cands = res.get("face_candidates") or []
    claimed = claimed_persons(rec) if cands else set()
    for h in cands:
        if h["value"] in claimed:
            n = h.get("score")
            h = dict(h, text_confirmed=True, evidence_pl=f"twarz podobna ({n} z 3 metod) i tekst wymienia tę osobę")
            rec.add("person_face", h["value"])
            rec.info.setdefault("identities", []).append(dict(kind="face", feature="person_face", source=source, **h))


def _cached(cache_dir: str, digest: str, compute) -> dict:
    from ftf.extractor.media import cached

    return cached(cache_dir, "identify", f"{digest}-{reference_fingerprint()}", VERSION, compute)


def image_identities(rec, path: str, rel: str, cache_dir: str, digest: str | None = None) -> None:
    if not available():
        return
    from ftf.extractor.common import file_sha256

    res = _cached(cache_dir, digest or file_sha256(path), lambda: analyse_image(path))
    apply(rec, res, rel)


def warm_image(path: str, cache_dir: str, digest: str | None = None) -> None:
    """image_identities' analysis into the cache only (extract.extract_item runs these in parallel)."""
    if not available():
        return
    from ftf.extractor.common import file_sha256

    _cached(cache_dir, digest or file_sha256(path), lambda: analyse_image(path))


def video_identities(rec, path: str, rel: str, cache_dir: str) -> None:
    if not available():
        return
    from ftf.extractor import video
    from ftf.extractor.common import file_sha256

    pre = video.take_side(path, VIDEO_FRAMES, VIDEO_WIDTH)  # always taken, so a cache hit frees it too
    res = _cached(cache_dir, file_sha256(path), lambda: analyse_video(path, pre))
    for bucket in ("faces", "face_candidates", "logos"):
        for h in res.get(bucket) or []:
            h.setdefault("frame", 0)
    apply(rec, res, rel)
