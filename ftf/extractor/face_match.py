"""Who is in a picture: precision-first person identification with classical OpenCV only.

Scam ads reuse the same press photos and interview frames of a celebrity, so the primary question
is "is this the same photo (or frame) as one in the gallery?", i.e. instance matching, not general
face recognition. Two components, combined with abstention:

  instance    Haar faces (frontal + profile, CLAHE, multi-scale). Around each face a head-and-shoulders
              region is normalised so the face is FACE_PX wide, SIFT keypoints are matched against
              every gallery entry (Lowe ratio test, one-to-one), and a RANSAC similarity transform
              (cv2.estimateAffinePartial2D) must explain at least MIN_INLIERS matches, of which
              MIN_FACE_INLIERS lie on the face itself, with a plausible scale and rotation and the face
              mapped onto the gallery face. Mirrored copies are tried too (ads flip photos). A match
              to a background person (negatives/) or a close second person means: abstain.
  appearance  eye-aligned 112x112 CLAHE faces; LBPH, Fisherfaces and HOG + nearest neighbour over the
              gallery faces (plus a background class). A weak vote: it can name a person only
              together with the text or OCR of the same material naming that person (identify.apply).

Decision: a name when instance matching passes, OR (the appearance vote passes AND the text names the
same person). Otherwise nothing. Thresholds: eval/face_match_eval.py (calibration split, zero false
names on background people and on wrong-name pairs).

Gallery (all under data/reference/, never sent anywhere):
  faces/<person>/          Wikimedia Commons photos (manifest.json)
  negatives/<key>/         other public people: background class, never named
  gallery_ads/<person>/    crops of PUBLIC Meta ads confirmed by a person (review.json human_label),
                           written by `eval/face_match_eval.py gallery`; starts empty
  gallery_auto/<person>/   self-training: public ad crops whose text names the person AND which
                           instance-matched a Commons photo of that person at a strict threshold
Each ad gallery directory has an index.json {file: {"box": [x, y, w, h], ...}} with the face box.
"""

from __future__ import annotations

import functools
import json
import os
import threading

import numpy as np

from ftf.extractor import identify as idf

cv2 = idf.cv2
HAVE_CV2 = idf.HAVE_CV2

VERSION = 1
BACKGROUND = idf.BACKGROUND
GALLERY_DIRS = (
    ("faces", "commons"),
    ("gallery_ads", "ad_human"),
    ("gallery_auto", "ad_auto"),
    ("negatives", "negative"),
)

# detection
DETECT_MIN = 50  # px, face box side in the analysed image
# instance matching
FACE_PX = 128  # face box width after normalisation
CTX_X, CTX_UP, CTX_DOWN = 0.7, 0.6, 1.4  # head-and-shoulders region around the face box (share of its side)
RATIO = 0.75
RANSAC_PX = 5.0
# eval/face_match_eval.py: every setting from 8/5 to 25/10 names all reuse edits with no false name on the
# calibration split; the hardest real negatives (different faces of the same Meta ad image, `pairs`) reach
# 8 inliers, so the thresholds keep a margin above that.
MIN_INLIERS = 14
MIN_FACE_INLIERS = 8
MIN_SPREAD = 0.3  # inliers on the face must span this share of the face width
SCALE_RANGE = (0.55, 1.8)  # normalised faces: the same photo maps at scale ~1
MAX_ANGLE = 25.0  # degrees
MAX_CENTRE_SHIFT = 0.35  # mapped face centre vs gallery face centre, share of the face width
SECOND_SHARE = 0.6  # another person (or the background) with this share of the best inliers: abstain
AUTO_MIN_INLIERS = 30
SHORTLIST = 8  # gallery entries verified per face (FLANN vote shortlist)  # self-training: stricter than MIN_INLIERS
# appearance (weak vote)
# margins (1 - d1/d2 between the nearest two classes); the strictest zero-false setting with the best
# leave-one-out recall on the calibration split (eval/face_match_eval.py)
LBPH_MARGIN, LBPH_MAX = 0.05, 62.0
FISHER_MARGIN = 0.30
HOG_MARGIN = 0.12
APPEARANCE_MIN_VOTES = 2  # of 3 methods name the same person, at most one names another

_tls = threading.local()
_lock = threading.Lock()
_build_lock = threading.Lock()  # the gallery and its index are built once, not by every worker thread at once


def _sift():
    if getattr(_tls, "sift", None) is None:
        _tls.sift = cv2.SIFT_create(nfeatures=1500, contrastThreshold=0.03)
    return _tls.sift


def _clahe():
    if getattr(_tls, "clahe", None) is None:
        _tls.clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return _tls.clahe


# ---------------------------------------------------------------- detection


def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / float(aw * ah + bw * bh - inter) if inter else 0.0


def detect(grey: np.ndarray, min_side: int = DETECT_MIN) -> list[dict]:
    """Face boxes (x, y, w, h) from Haar frontal (alt2, default) and profile cascades (both directions)
    on a CLAHE-equalised image; overlapping boxes merged (frontal wins). dict(box, pose)."""
    eq = _clahe().apply(grey)
    W = grey.shape[1]
    found: list[tuple[tuple[int, ...], str, int]] = []
    for name, n in (("haarcascade_frontalface_alt2.xml", 5), ("haarcascade_frontalface_default.xml", 8)):
        boxes = idf._cascade(name).detectMultiScale(eq, scaleFactor=1.1, minNeighbors=n, minSize=(min_side, min_side))
        found.extend((tuple(int(v) for v in b), "frontal", 0) for b in boxes)
    prof = idf._cascade("haarcascade_profileface.xml")
    for flip in (False, True):
        img = eq[:, ::-1] if flip else eq
        for x, y, w, h in prof.detectMultiScale(
            np.ascontiguousarray(img), scaleFactor=1.1, minNeighbors=6, minSize=(min_side, min_side)
        ):
            x = W - x - w if flip else x
            found.append(((int(x), int(y), int(w), int(h)), "profile", 1))
    found.sort(key=lambda f: (f[2], -f[0][2]))
    out: list[dict] = []
    for box, pose, _ in found:
        if all(_iou(box, o["box"]) < 0.3 for o in out):
            out.append(dict(box=box, pose=pose))
    return out


# ---------------------------------------------------------------- instance matching


def region(grey: np.ndarray, box) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """Head-and-shoulders region around a face box, scaled so the face is FACE_PX wide, and the face
    box in region coordinates."""
    x, y, w, h = box
    x0, x1 = max(0, int(x - CTX_X * w)), min(grey.shape[1], int(x + w + CTX_X * w))
    y0, y1 = max(0, int(y - CTX_UP * h)), min(grey.shape[0], int(y + h + CTX_DOWN * h))
    s = FACE_PX / float(w)
    crop = grey[y0:y1, x0:x1]
    size = (max(8, round(crop.shape[1] * s)), max(8, round(crop.shape[0] * s)))
    reg = cv2.resize(crop, size, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    reg = _clahe().apply(reg)
    return reg, ((x - x0) * s, (y - y0) * s, w * s, h * s)


def features(reg: np.ndarray, fbox) -> dict | None:
    kps, des = _sift().detectAndCompute(reg, None)
    if des is None or len(kps) < MIN_FACE_INLIERS:
        return None
    return dict(pts=np.float32([k.pt for k in kps]), des=des, fbox=fbox, shape=reg.shape)


def query_features(grey: np.ndarray, box) -> list[dict]:
    """SIFT of the region and of its mirror image (mirror flag set)."""
    reg, fb = region(grey, box)
    out = []
    for mirrored in (False, True):
        r = np.ascontiguousarray(reg[:, ::-1]) if mirrored else reg
        f = (reg.shape[1] - fb[0] - fb[2], fb[1], fb[2], fb[3]) if mirrored else fb
        q = features(r, f)
        if q:
            q["mirrored"] = mirrored
            out.append(q)
    return out


def _inside(pts: np.ndarray, fbox, grow: float = 0.0) -> np.ndarray:
    x, y, w, h = fbox
    return (
        (pts[:, 0] >= x - grow * w)
        & (pts[:, 0] <= x + w + grow * w)
        & (pts[:, 1] >= y - grow * h)
        & (pts[:, 1] <= y + h + grow * h)
    )


def _matcher():
    if getattr(_tls, "bf", None) is None:
        _tls.bf = cv2.BFMatcher(cv2.NORM_L2)
    return _tls.bf


def match_pair(q: dict, g: dict) -> dict | None:
    """Ratio-test matches q -> g, RANSAC similarity, plausibility checks. Returns inlier counts or None."""
    if len(g["des"]) < 2:
        return None
    pairs = _matcher().knnMatch(q["des"], g["des"], k=2)
    best: dict[int, tuple[float, int]] = {}
    for p in pairs:
        if len(p) == 2 and p[0].distance < RATIO * p[1].distance:
            t = p[0].trainIdx
            if t not in best or p[0].distance < best[t][0]:
                best[t] = (p[0].distance, p[0].queryIdx)
    if len(best) < MIN_FACE_INLIERS:
        return None
    src = np.float32([q["pts"][qi] for _, qi in best.values()])
    dst = np.float32([g["pts"][t] for t in best])
    M, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=RANSAC_PX, maxIters=2000)
    if M is None:
        return None
    inl = mask.ravel().astype(bool)
    n = int(inl.sum())
    if n < MIN_FACE_INLIERS:
        return None
    scale = float(np.hypot(M[0, 0], M[1, 0]))
    angle = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
    qx, qy, qw, qh = q["fbox"]
    cq = M @ np.array([qx + qw / 2, qy + qh / 2, 1.0])
    gx, gy, gw, gh = g["fbox"]
    shift = float(np.hypot(cq[0] - (gx + gw / 2), cq[1] - (gy + gh / 2)) / gw)
    on_face = inl & _inside(src, q["fbox"]) & _inside(dst, g["fbox"])
    nf = int(on_face.sum())
    spread = float(np.ptp(src[on_face, 0]) / qw) if nf >= 2 else 0.0
    return dict(
        inliers=n,
        face_inliers=nf,
        matches=len(best),
        scale=round(scale, 2),
        angle=round(angle, 1),
        shift=round(shift, 2),
        spread=round(spread, 2),
    )


def plausible(m: dict | None, min_inliers: int = MIN_INLIERS, min_face: int = MIN_FACE_INLIERS) -> bool:
    return bool(
        m
        and m["inliers"] >= min_inliers
        and m["face_inliers"] >= min_face
        and m["spread"] >= MIN_SPREAD
        and SCALE_RANGE[0] <= m["scale"] <= SCALE_RANGE[1]
        and abs(m["angle"]) <= MAX_ANGLE
        and m["shift"] <= MAX_CENTRE_SHIFT
    )


class Gallery:
    """SIFT features (instance matching) and aligned crops (appearance) of the gallery entries."""

    def __init__(self, entries: list[dict]):
        self.all_entries = entries
        self.entries = [e for e in entries if e.get("feat")]
        self.appearance = AppearanceModel(
            [e["aligned"] for e in entries if e.get("aligned") is not None],
            [e["person"] for e in entries if e.get("aligned") is not None],
        )

    def persons(self) -> set[str]:
        return {e["person"] for e in self.entries} - {BACKGROUND}

    def _index(self):
        """FLANN (kd-tree) over all gallery descriptors, for the shortlist."""
        with _build_lock:
            return self._build_index()

    def _build_index(self):
        if getattr(self, "_flann", None) is None:
            self._owner = np.concatenate([np.full(len(e["feat"]["des"]), i) for i, e in enumerate(self.entries)])
            fl = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=64))
            fl.add([np.vstack([e["feat"]["des"] for e in self.entries]).astype(np.float32)])
            fl.train()
            self._flann = fl
        return self._flann

    def shortlist(self, qs: list[dict], k: int = SHORTLIST) -> list[int]:
        """Entries with the most distinctive nearest-neighbour votes (ratio against the 6th neighbour, so
        duplicates of one photo in the gallery do not cancel each other); only these are verified."""
        if len(self.entries) <= k:
            return list(range(len(self.entries)))
        fl = self._index()
        votes: dict[int, int] = {}
        for q in qs:
            seen: dict[int, set[int]] = {}
            for ms in fl.knnMatch(q["des"].astype(np.float32), k=6):
                if len(ms) < 6:
                    continue
                for m in ms[:-1]:
                    if m.distance < RATIO * ms[-1].distance:
                        seen.setdefault(int(self._owner[m.trainIdx]), set()).add(m.queryIdx)
            for i, qi in seen.items():
                votes[i] = max(votes.get(i, 0), len(qi))
        ranked = sorted(votes, key=lambda i: -votes[i])
        return [i for i in ranked[:k] if votes[i] >= MIN_FACE_INLIERS]

    def match(self, qs: list[dict], kinds: set[str] | None = None, exhaustive: bool = False) -> list[dict]:
        """Best match per (shortlisted) gallery entry over both mirror states, plausible first, by inliers."""
        out = []
        idx = range(len(self.entries)) if exhaustive else self.shortlist(qs)
        for i in idx:
            e = self.entries[i]
            if kinds and e["kind"] not in kinds:
                continue
            best = None
            for q in qs:
                m = match_pair(q, e["feat"])
                if m and (best is None or (plausible(m), m["inliers"]) > (plausible(best), best["inliers"])):
                    best = dict(m, mirrored=q["mirrored"])
            if best:
                out.append(dict(best, person=e["person"], reference=e["rel"], kind=e["kind"]))
        out.sort(key=lambda m: (plausible(m), m["inliers"]), reverse=True)
        return out

    def identify_instance(
        self, qs: list[dict], min_inliers: int = MIN_INLIERS, kinds: set[str] | None = None
    ) -> tuple[dict | None, dict]:
        """(hit or None, diagnostics). A hit is the best plausible match when no other person (or the
        background) comes within SECOND_SHARE of its inliers."""
        ms = self.match(qs, kinds)
        diag = dict(best=ms[0] if ms else None)
        ok = [m for m in ms if plausible(m, min_inliers)]
        if not ok:
            return None, diag
        top = ok[0]
        rivals = [m for m in ms if m["person"] != top["person"] and m["inliers"] >= SECOND_SHARE * top["inliers"]]
        rivals = [m for m in rivals if plausible(m, max(MIN_FACE_INLIERS, int(SECOND_SHARE * top["inliers"])))]
        if top["person"] == BACKGROUND or rivals:
            diag["abstain"] = "background" if top["person"] == BACKGROUND else "rival"
            return None, diag
        hit = dict(
            value=top["person"],
            method="instance",
            score=top["inliers"],
            inliers=top["inliers"],
            face_inliers=top["face_inliers"],
            reference=top["reference"],
            reference_kind=top["kind"],
            scale=top["scale"],
            angle=top["angle"],
            mirrored=top["mirrored"],
            runner_up=next((m["person"] for m in ms if m["person"] != top["person"]), None),
            runner_up_inliers=next((m["inliers"] for m in ms if m["person"] != top["person"]), 0),
        )
        hit["evidence_pl"] = (
            f"to samo zdjęcie co w galerii: {top['reference']}, {top['inliers']} dopasowanych punktów"
            + (" (odbicie lustrzane)" if top["mirrored"] else "")
        )
        return hit, diag


# ---------------------------------------------------------------- appearance (weak vote)


def _hog():
    if getattr(_tls, "hog", None) is None:
        _tls.hog = cv2.HOGDescriptor((112, 112), (16, 16), (8, 8), (8, 8), 9)
    return _tls.hog


def hog_vec(crop: np.ndarray) -> np.ndarray:
    v = _hog().compute(crop).ravel().astype(np.float32)
    return v / (np.linalg.norm(v) + 1e-6)


def _margin(d: dict[str, float]) -> tuple[str, float, float, str] | None:
    if len(d) < 2:
        return None
    (p1, d1), (p2, d2) = sorted(d.items(), key=lambda kv: kv[1])[:2]
    return p1, d1, (1 - d1 / d2) if d2 > 0 else 0.0, p2


class AppearanceModel:
    """LBPH, Fisherfaces and HOG nearest neighbour over aligned 112x112 crops (plus mirrors)."""

    def __init__(self, crops: list[np.ndarray], keys: list[str]):
        self.ok = len(set(keys)) >= 2 and len(crops) >= 3
        if not self.ok:
            return
        self.names = sorted(set(keys))
        labels = [self.names.index(k) for k in keys]
        imgs = list(crops) + [np.ascontiguousarray(c[:, ::-1]) for c in crops]
        lab = np.array(labels + labels, dtype=np.int32)
        self.lbph = cv2.face.LBPHFaceRecognizer_create(radius=2, neighbors=8, grid_x=7, grid_y=7)
        self.lbph.train(imgs, lab)
        self.fisher = cv2.face.FisherFaceRecognizer_create()
        self.fisher.train(imgs, lab)
        self.hogs = np.stack([hog_vec(c) for c in imgs])
        self.hog_labels = lab

    def _collect(self, model, crop) -> dict[str, float]:
        coll = cv2.face.StandardCollector_create()
        with _lock:
            model.predict_collect(crop, coll)
        best: dict[str, float] = {}
        for label, dist in coll.getResults(sorted=True):
            n = self.names[label]
            best[n] = min(best.get(n, 1e18), float(dist))
        return best

    def distances(self, crop: np.ndarray) -> dict[str, dict[str, float]]:
        h = 1 - self.hogs @ hog_vec(crop)
        hog: dict[str, float] = {}
        for lab, d in zip(self.hog_labels, h, strict=True):
            n = self.names[lab]
            hog[n] = min(hog.get(n, 9.0), float(d))
        return dict(lbph=self._collect(self.lbph, crop), fisher=self._collect(self.fisher, crop), hog=hog)

    def votes(self, crop: np.ndarray, th: dict | None = None) -> dict:
        """Per method: nearest person, distance, margin and whether it passes its strict threshold."""
        th = th or dict(lbph=(LBPH_MARGIN, LBPH_MAX), fisher=(FISHER_MARGIN, 1e18), hog=(HOG_MARGIN, 9.0))
        out = {}
        for meth, d in self.distances(crop).items():
            r = _margin(d)
            if not r:
                continue
            p, d1, mg, second = r
            mmin, dmax = th[meth]
            out[meth] = dict(
                person=p,
                distance=round(d1, 3),
                margin=round(mg, 3),
                runner_up=second,
                passes=p != BACKGROUND and mg >= mmin and d1 <= dmax,
            )
        return out

    def candidate(self, crop: np.ndarray, min_votes: int = APPEARANCE_MIN_VOTES, th: dict | None = None) -> dict | None:
        """A person named by at least min_votes methods (each passing its margin); the remaining methods
        may point elsewhere (with 2 of 3: one dissent at most)."""
        if not self.ok:
            return None
        v = self.votes(crop, th)
        passing = [x["person"] for x in v.values() if x["passes"]]
        nearest = {x["person"] for x in v.values()}
        if not passing:
            return None
        p = max(set(passing), key=passing.count)
        if passing.count(p) < min_votes or len(nearest - {p}) > len(v) - min_votes:
            return None
        return dict(value=p, method="appearance", score=passing.count(p), votes=v, requires_text=True)


# ---------------------------------------------------------------- building the gallery


def _ad_index(d: str) -> dict:
    try:
        with open(os.path.join(d, "index.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def gallery_files(ref_dir: str | None = None) -> list[tuple[str, str, str, dict]]:
    """(person, kind, path, meta) of every gallery image; meta may hold the face box."""
    ref_dir = ref_dir or idf.REFERENCE_DIR
    out: list[tuple[str, str, str, dict]] = []
    for sub, kind in GALLERY_DIRS:
        root = os.path.join(ref_dir, sub)
        if not os.path.isdir(root):
            continue
        for key in sorted(os.listdir(root)):
            d = os.path.join(root, key)
            if not os.path.isdir(d):
                continue
            idx = _ad_index(d)
            person = BACKGROUND if kind == "negative" else key
            out.extend(
                (person, kind, os.path.join(d, f), idx.get(f, {}))
                for f in sorted(os.listdir(d))
                if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            )
    return out


def _aligned(grey: np.ndarray, box) -> np.ndarray | None:
    """Eye-aligned 112x112 CLAHE crop (identify.align), None without an eye pair."""
    x, y, w, h = box
    eyes = idf.find_eyes(cv2.equalizeHist(grey[y : y + h, x : x + w]))
    if eyes is None:
        return None
    (le, re_) = eyes
    return idf.align(grey, box, (x + le[0], y + le[1]), (x + re_[0], y + re_[1]))


def entry(person: str, kind: str, path: str, meta: dict, ref_dir: str) -> dict | None:
    grey = idf.load_grey(path)
    box = meta.get("box")
    if box:  # ad gallery images are small context regions saved with their face box
        box = tuple(int(v) for v in box)
    else:
        faces = detect(grey, min_side=40)
        frontal = [f for f in faces if f["pose"] == "frontal"] or faces
        if not frontal:
            return None
        box = max(frontal, key=lambda f: f["box"][2])["box"]
    reg, fb = region(grey, box)
    return dict(
        person=person,
        kind=kind,
        rel=os.path.relpath(path, ref_dir),
        box=box,
        feat=features(reg, fb),
        aligned=_aligned(grey, box),
    )


@functools.lru_cache(maxsize=4)
def _gallery(ref_dir: str, fingerprint: str) -> Gallery | None:
    from concurrent.futures import ThreadPoolExecutor

    def one(f):
        person, kind, path, meta = f
        try:
            return entry(person, kind, path, meta, ref_dir)
        except (OSError, ValueError, cv2.error):  # unreadable gallery image: skipped
            return None

    files = gallery_files(ref_dir)
    path = _store_path(ref_dir, fingerprint, files)
    entries = _load_entries(path)
    if entries is None:
        # OpenCV releases the GIL, so the entries are built in parallel; map keeps the file order
        with ThreadPoolExecutor(min(8, os.cpu_count() or 2)) as pool:
            entries = [e for e in pool.map(one, files) if e]
        _save_entries(path, entries)
    g = Gallery(entries)
    return g if g.persons() else None


# The gallery's SIFT features and aligned crops are stored once per reference base (and matcher version,
# OpenCV version, face boxes) under data/reference/_index/, so a new process loads them in well under a
# second instead of re-detecting and re-describing every gallery photo (~10 s). Plain .npz, no pickle.


def _store_path(ref_dir: str, fingerprint: str, files) -> str:
    import hashlib

    h = hashlib.sha256(f"{fingerprint}/{cv2.__version__}".encode())
    for person, kind, path, meta in files:
        h.update(f"{kind}/{person}/{os.path.basename(path)}:{json.dumps(meta, sort_keys=True)}".encode())
    return os.path.join(ref_dir, "_index", f"gallery-{h.hexdigest()[:16]}.npz")


def _save_entries(path: str, entries: list[dict]) -> None:
    arrays, meta = {}, []
    for i, e in enumerate(entries):
        m = dict(person=e["person"], kind=e["kind"], rel=e["rel"], box=[int(v) for v in e["box"]])
        if e.get("feat"):
            f = e["feat"]
            arrays[f"pts{i}"], arrays[f"des{i}"] = f["pts"], f["des"]
            m["fbox"], m["shape"] = [float(v) for v in f["fbox"]], [int(v) for v in f["shape"]]
        if e.get("aligned") is not None:
            arrays[f"aligned{i}"] = e["aligned"]
        meta.append(m)
    arrays["meta"] = np.array(json.dumps(meta))
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp.npz"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        np.savez(tmp, **arrays)
        os.replace(tmp, path)
    except OSError:  # read-only reference base: the gallery is simply rebuilt next time
        if os.path.exists(tmp):
            os.remove(tmp)


def _load_entries(path: str) -> list[dict] | None:
    try:
        with np.load(path, allow_pickle=False) as z:
            out = []
            for i, m in enumerate(json.loads(str(z["meta"]))):
                e = dict(person=m["person"], kind=m["kind"], rel=m["rel"], box=tuple(m["box"]), feat=None, aligned=None)
                if "fbox" in m:
                    e["feat"] = dict(pts=z[f"pts{i}"], des=z[f"des{i}"], fbox=tuple(m["fbox"]), shape=tuple(m["shape"]))
                if f"aligned{i}" in z.files:
                    e["aligned"] = z[f"aligned{i}"]
                out.append(e)
            return out
    except (OSError, ValueError, KeyError):
        return None


def gallery() -> Gallery | None:
    if not HAVE_CV2:
        return None
    with _build_lock:
        return _gallery(idf.REFERENCE_DIR, fingerprint())


def fingerprint(ref_dir: str | None = None) -> str:
    import hashlib

    h = hashlib.sha256(f"fm{VERSION}".encode())
    files = gallery_files(ref_dir)
    for person, kind, path, _meta in files:
        h.update(f"{kind}/{person}/{os.path.basename(path)}:{os.path.getsize(path)}".encode())
    return h.hexdigest()[:12] if files else ""


# ---------------------------------------------------------------- analysis


def identify_face(g: Gallery, grey: np.ndarray, box, pose: str = "frontal") -> dict | None:
    """Instance hit, else an appearance candidate (requires_text), else None."""
    hit, _ = g.identify_instance(query_features(grey, box))
    if hit:
        return hit
    if pose == "frontal" and g.appearance.ok:
        crop = _aligned(grey, tuple(int(v) for v in box))
        if crop is not None:
            return g.appearance.candidate(crop)
    return None


def analyse_faces(grey: np.ndarray) -> tuple[list[dict], list[dict]]:
    """(named faces, appearance candidates that still need the text to name the same person)."""
    faces = detect(grey)  # first: no face means no gallery to load
    g = gallery() if faces else None
    if g is None:
        return [], []
    named, cands = [], []
    for f in faces:
        h = identify_face(g, grey, f["box"], f["pose"])
        if not h:
            continue
        h = dict(h, box=list(f["box"]))
        (named if h["method"] == "instance" else cands).append(h)
    return named, cands
