"""Calibrate and test person identification by instance matching + appearance vote (ftf/extractor/face_match.py).

  python -I eval/face_match_eval.py calibrate        sweep thresholds on the calibration split, report test once
  python -I eval/face_match_eval.py gallery          copy human-confirmed ad crops (review.json) to gallery_ads/
  python -I eval/face_match_eval.py autogallery      self-training: text-named ad crops that instance-match Commons
  python -I eval/face_match_eval.py meta [OUT]       run on every crop of data/eval/faces_meta (box from index.json)
  python -I eval/face_match_eval.py pairs            hard negatives: different faces of the same ad image
  python -I eval/face_match_eval.py reuse            the same photo across different ad images (clusters)
  python -I eval/face_match_eval.py timing [N]       seconds per ad image (detection + identification)

Everything is local: data/reference/ and the public Meta crops under data/eval/. Nothing is sent anywhere.

Splits: data/reference/splits.json when present ({"calibration": [rel paths], "test": [...]}, or
{rel path: split}); otherwise a fixed hash split of the reference photos (by file) and of the
negatives (by person).

Sets:
  reuse+     scam-ad style edits of a Commons photo (crop, rescale to a 50-260 px face, small rotation,
             mirror, colour/gamma, JPEG, text band, play button, canvas): instance matching must name it
  heldout    other photos of the reference people (faces_heldout/; calibration: leave-one-out faces/)
  background negatives/ photos (other public people) with the same edits: any name is a false name
  wrong-name every positive with the text naming each OTHER reference person, and every background photo
             with the text naming each reference person: any name other than the truth is a false name
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import random
import shutil
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from ftf.extractor import face_match as fm  # noqa: E402
from ftf.extractor import identify as idf  # noqa: E402

cv2 = fm.cv2
REF = idf.REFERENCE_DIR
FACES_META = os.path.join(HERE, "data", "eval", "faces_meta")
META = os.path.join(HERE, "data", "eval", "meta_pl")
VARIANTS = 3


# ---------------------------------------------------------------- splits


def _h(s: str) -> int:
    return int(hashlib.sha256(s.encode()).hexdigest()[:8], 16)


def split_of(rel: str) -> str:
    path = os.path.join(REF, "splits.json")
    if os.path.exists(path):
        sp = json.load(open(path))
        if "calibration" in sp or "test" in sp:
            for k in ("calibration", "test"):
                if rel in (sp.get(k) or []):
                    return k
        elif rel in sp:
            return "calibration" if str(sp[rel]).startswith("cal") else "test"
    parts = rel.split("/")
    key = parts[1] if parts[0] == "negatives" else rel  # negatives: by person (open set)
    return "calibration" if _h(key) % 2 == 0 else "test"


# ---------------------------------------------------------------- synthetic reuse edits


def reuse_edit(rgb: np.ndarray, box, rng: random.Random) -> np.ndarray:
    """A scam-ad style reuse of a photo around a face box."""
    x, y, w, h = box
    H, W = rgb.shape[:2]
    g = rng.uniform(1.6, 4.0)
    cx, cy = x + w / 2 + rng.uniform(-0.3, 0.3) * w, y + h / 2 + rng.uniform(0, 0.6) * h
    x0, x1 = int(max(0, cx - g * w)), int(min(W, cx + g * w))
    y0, y1 = int(max(0, cy - g * h)), int(min(H, cy + g * h * 1.2))
    im = rgb[y0:y1, x0:x1]
    face = rng.uniform(50, 260)
    s = face / w
    im = cv2.resize(im, (max(16, int(im.shape[1] * s)), max(16, int(im.shape[0] * s))), interpolation=cv2.INTER_AREA)
    if rng.random() < 0.3:
        im = im[:, ::-1]
    ang = rng.uniform(-6, 6)
    M = cv2.getRotationMatrix2D((im.shape[1] / 2, im.shape[0] / 2), ang, 1.0)
    im = cv2.warpAffine(im, M, (im.shape[1], im.shape[0]), borderMode=cv2.BORDER_REFLECT)
    f = im.astype(np.float32) / 255
    f = np.clip((f ** rng.uniform(0.7, 1.4)) * rng.uniform(0.8, 1.2) + rng.uniform(-0.08, 0.08), 0, 1)
    grey = f.mean(2, keepdims=True)
    f = np.clip(grey + (f - grey) * rng.uniform(0.5, 1.6), 0, 1)
    im = (f * 255).astype(np.uint8)
    im = np.ascontiguousarray(im)
    if rng.random() < 0.6:  # text band
        bh = int(im.shape[0] * rng.uniform(0.1, 0.2))
        col = tuple(int(v) for v in np.array(rng.choices(range(256), k=3)))
        cv2.rectangle(im, (0, im.shape[0] - bh), (im.shape[1], im.shape[0]), col, -1)
        cv2.putText(
            im, "PILNE! " + str(rng.randint(100, 999)), (5, im.shape[0] - bh // 3), 0, bh / 40, (255, 255, 255), 2
        )
    if rng.random() < 0.3:  # play button
        r = int(min(im.shape[:2]) * 0.12)
        c = (int(im.shape[1] * rng.uniform(0.3, 0.7)), int(im.shape[0] * rng.uniform(0.5, 0.8)))
        cv2.circle(im, c, r, (255, 255, 255), 3)
    if rng.random() < 0.4:  # placed on an ad canvas
        pad = [int(rng.uniform(0.05, 0.5) * im.shape[i % 2]) for i in range(4)]
        col = [rng.randint(0, 255) for _ in range(3)]
        im = cv2.copyMakeBorder(im, pad[0], pad[1], pad[2], pad[3], cv2.BORDER_CONSTANT, value=col)
    q = rng.randint(35, 85)
    _ok, buf = cv2.imencode(".jpg", im[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, q])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)[:, :, ::-1]


def rgb_of(path: str) -> np.ndarray:
    from PIL import Image

    from ftf.extractor import images

    return np.asarray(images.to_rgb(Image.open(path)).convert("RGB"))


def grey_of(rgb: np.ndarray) -> np.ndarray:
    return idf.load_grey(rgb)


# ---------------------------------------------------------------- per-query records


def face_records(gal: fm.Gallery, grey: np.ndarray, loo: str | None = None) -> list[dict]:
    """Per detected face: all entry matches (for the threshold sweep) and appearance distances."""
    out = []
    for f in fm.detect(grey):
        qs = fm.query_features(grey, f["box"])
        ms = [m for m in gal.match(qs) if m["reference"] != loo]
        crop = fm._aligned(grey, tuple(f["box"])) if f["pose"] == "frontal" else None
        out.append(dict(box=f["box"], pose=f["pose"], matches=ms, crop=crop))
    return out


def instance_decision(ms: list[dict], min_inl: int, min_face: int) -> str | None:
    ok = [m for m in ms if fm.plausible(m, min_inl, min_face)]
    if not ok:
        return None
    top = ok[0] if ok[0]["inliers"] == max(m["inliers"] for m in ok) else max(ok, key=lambda m: m["inliers"])
    for m in ms:
        if (
            m["person"] != top["person"]
            and m["inliers"] >= fm.SECOND_SHARE * top["inliers"]
            and fm.plausible(m, max(fm.MIN_FACE_INLIERS, int(fm.SECOND_SHARE * top["inliers"])))
        ):
            return None
    return None if top["person"] == fm.BACKGROUND else top["person"]


def appearance_decision(model: fm.AppearanceModel, crop, th: dict, votes: int) -> str | None:
    if crop is None or not model.ok:
        return None
    c = model.candidate(crop, votes, th)
    return c["value"] if c else None


# ---------------------------------------------------------------- calibrate


def _gallery_from(files) -> fm.Gallery:
    ents = []
    for person, kind, path, meta in files:
        e = fm.entry(person, kind, path, meta, REF)
        if e:
            ents.append(e)
    return fm.Gallery(ents)


def calibrate() -> None:
    files = fm.gallery_files()
    commons = [f for f in files if f[1] == "commons"]
    negs = [f for f in files if f[1] == "negative"]
    heldout = [(k, p) for k, p in idf._files("faces_heldout")]
    t0 = time.time()
    # instance gallery: Commons only (background people are NOT in it: the hard open-set case)
    gal = _gallery_from(commons)
    # appearance models: Commons + background of the OTHER split's negatives
    app = {}
    for sp in ("calibration", "test"):
        other = [f for f in negs if split_of(os.path.relpath(f[2], REF)) != sp]
        g2 = _gallery_from(commons + other)
        app[sp] = g2
    print(f"galleries built in {time.time() - t0:.1f}s; commons entries {len(gal.entries)}", flush=True)

    rows = []  # dict(split, set, truth, faces=[records])

    def add(split, kind, truth, grey, loo=None):
        rows.append(dict(split=split, set=kind, truth=truth, loo=loo, faces=face_records(gal, grey, loo)))

    for person, kind, path, meta in commons + negs:
        rel = os.path.relpath(path, REF)
        sp = split_of(rel)
        rgb = rgb_of(path)
        e = (
            next((x for x in gal.entries if x["rel"] == rel), None)
            if kind == "commons"
            else fm.entry(person, kind, path, meta, REF)
        )
        if e is None:
            continue
        s = rgb.shape[1] / grey_of(rgb).shape[1]
        box = tuple(int(v * s) for v in e["box"])
        rng = random.Random(_h(rel))
        for _ in range(VARIANTS):
            q = reuse_edit(rgb, box, rng)
            add(sp, "reuse+" if kind == "commons" else "background", person if kind == "commons" else None, grey_of(q))
        if kind == "commons" and sp == "calibration":
            add(sp, "heldout", person, grey_of(rgb), loo=rel)  # leave-one-out: other photos of the person
    for person, path in heldout:
        add("test", "heldout", person, idf.load_grey(path))
    # the appearance crops are scored against the split's appearance model; LOO for calibration Commons
    print(f"{len(rows)} queries in {time.time() - t0:.1f}s", flush=True)

    persons = sorted(gal.persons())

    def evaluate(split, min_inl, min_face, th, votes):
        st = collections.defaultdict(collections.Counter)
        for r in rows:
            if r["split"] != split:
                continue
            truth = r["truth"]
            text_sets = [(truth, "right")] if truth else []
            text_sets += [(p, "wrong") for p in persons if p != truth]
            inst_names = {instance_decision(f["matches"], min_inl, min_face) for f in r["faces"]} - {None}
            st[r["set"]]["n"] += 1
            # instance component alone
            st[r["set"]]["inst_named"] += bool(inst_names)
            st[r["set"]]["inst_correct"] += truth in inst_names
            st[r["set"]]["inst_false"] += len(inst_names - {truth})
            # appearance component alone (before the text gate), only for frontal faces
            app_names = set()
            if r["set"] != "reuse+":
                for f in r["faces"]:
                    n = appearance_decision(app_model(app, split, r.get("loo")), f["crop"], th, votes)
                    if n:
                        app_names.add(n)
                st[r["set"]]["app_named"] += bool(app_names)
                st[r["set"]]["app_correct"] += truth in app_names
                st[r["set"]]["app_false"] += len(app_names - {truth})
            # ensemble: instance OR (appearance AND text names that person); every text variant counts
            for text, how in text_sets:
                names = inst_names | (app_names & {text})
                st[r["set"]][f"ens_{how}_n"] += 1
                st[r["set"]][f"ens_{how}_correct"] += truth in names
                st[r["set"]][f"ens_{how}_false"] += len(names - {truth})
        return st

    th0 = dict(lbph=(fm.LBPH_MARGIN, fm.LBPH_MAX), fisher=(fm.FISHER_MARGIN, 1e18), hog=(fm.HOG_MARGIN, 9.0))
    print(
        "\n-- instance sweep (calibration): min_inliers min_face | reuse+ recall | false names (reuse+, background, heldout)"
    )
    best_inst = None
    for mi in (8, 10, 12, 14, 16, 20, 25):
        for mf in (5, 6, 8, 10):
            if mf > mi:
                continue
            st = evaluate_instance(rows, "calibration", mi, mf)
            fal = st["reuse+"]["inst_false"] + st["background"]["inst_false"] + st["heldout"]["inst_false"]
            rec = st["reuse+"]["inst_correct"] / max(1, st["reuse+"]["n"])
            print(
                f"   {mi:3d} {mf:3d} | {rec:.3f} | {st['reuse+']['inst_false']} {st['background']['inst_false']} {st['heldout']['inst_false']}"
            )
            if fal == 0 and (best_inst is None or rec >= best_inst[2]):
                best_inst = (mi, mf, rec)
    print("strictest zero-false setting with the best recall:", best_inst)
    mi, mf = fm.MIN_INLIERS, fm.MIN_FACE_INLIERS  # see the module: margin over the `pairs` hard negatives
    print("used (module constants):", mi, mf)

    print(
        "\n-- appearance sweep (calibration): votes lbph fisher hog margins | heldout recall | false (heldout, background)"
    )
    best_app = None
    for votes in (2, 3):
        for lm in (0.05, 0.10, 0.15):
            for fmg in (0.10, 0.2, 0.3):
                for hm in (0.04, 0.08, 0.12):
                    th = dict(lbph=(lm, fm.LBPH_MAX), fisher=(fmg, 1e18), hog=(hm, 9.0))
                    st = evaluate_app(rows, app, "calibration", th, votes)
                    fal = st["heldout"]["app_false_textgated"] + st["background"]["app_false_textgated"]
                    rec = st["heldout"]["app_correct"] / max(1, st["heldout"]["n"])
                    if fal == 0 and (best_app is None or rec >= best_app[1]):  # ties: the stricter
                        best_app = ((votes, th), rec)
                    print(
                        f"   {votes} {lm:.2f} {fmg:.2f} {hm:.2f} | {rec:.3f} | {st['heldout']['app_false_textgated']} {st['background']['app_false_textgated']}"
                    )
    print("chosen appearance:", best_app)
    votes, th = best_app[0] if best_app else (3, th0)

    for split in ("calibration", "test"):
        st = evaluate(split, mi, mf, th, votes)
        print(f"\n== {split}")
        for k, c in st.items():
            print("  ", k, dict(c))
    json.dump(
        dict(min_inliers=mi, min_face_inliers=mf, appearance_votes=votes, appearance_thresholds=th),
        open(os.path.join(FACES_META, "face_match_calibration.json"), "w"),
        indent=1,
    )


_app_cache: dict = {}


def app_model(app: dict, split: str, loo: str | None) -> fm.AppearanceModel:
    """The split's appearance model, without the query's own Commons photo when loo is set."""
    key = (split, loo)
    if key not in _app_cache:
        ents = [e for e in app[split].all_entries if e["aligned"] is not None and e["rel"] != loo]
        _app_cache[key] = fm.AppearanceModel([e["aligned"] for e in ents], [e["person"] for e in ents])
    return _app_cache[key]


def evaluate_instance(rows, split, mi, mf):
    st = collections.defaultdict(collections.Counter)
    for r in rows:
        if r["split"] != split:
            continue
        names = {instance_decision(f["matches"], mi, mf) for f in r["faces"]} - {None}
        st[r["set"]]["n"] += 1
        st[r["set"]]["inst_correct"] += r["truth"] in names
        st[r["set"]]["inst_false"] += len(names - {r["truth"]})
    return st


def evaluate_app(rows, app, split, th, votes):
    """Appearance alone, then gated by text: a false name needs the text to name the voted (wrong) person,
    which the wrong-name pairs always provide, so every wrong vote counts as a false name."""
    st = collections.defaultdict(collections.Counter)
    for r in rows:
        if r["split"] != split or r["set"] == "reuse+":
            continue
        names = set()
        for f in r["faces"]:
            n = appearance_decision(app_model(app, split, r.get("loo")), f["crop"], th, votes)
            if n:
                names.add(n)
        st[r["set"]]["n"] += 1
        st[r["set"]]["app_correct"] += r["truth"] in names
        st[r["set"]]["app_false_textgated"] += len(names - {r["truth"]})
    return st


# ---------------------------------------------------------------- ad galleries


def _save_region(src_path: str, box, out_dir: str, name: str, meta: dict) -> None:
    """Face + context region of a public ad image and its face box, into out_dir/<name>.jpg + index.json."""
    rgb = rgb_of(src_path)
    x, y, w, h = box
    x0, y0 = max(0, int(x - 1.0 * w)), max(0, int(y - 0.8 * h))
    x1, y1 = min(rgb.shape[1], int(x + 2.0 * w)), min(rgb.shape[0], int(y + 2.6 * h))
    os.makedirs(out_dir, exist_ok=True)
    cv2.imwrite(os.path.join(out_dir, name + ".jpg"), rgb[y0:y1, x0:x1, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 92])
    idx_path = os.path.join(out_dir, "index.json")
    idx = json.load(open(idx_path)) if os.path.exists(idx_path) else {}
    idx[name + ".jpg"] = dict(meta, box=[int(x - x0), int(y - y0), int(w), int(h)])
    json.dump(idx, open(idx_path, "w"), indent=1, ensure_ascii=False)


def _orig_box(r: dict) -> list[int]:
    """index.json boxes are in the original image (face_crops.py scales back); keep as is."""
    return r["box"]


def sync_gallery_ads() -> int:
    """gallery_ads/<person>/ from review.json crops a person labelled with a reference key (quality null)."""
    review = json.load(open(os.path.join(FACES_META, "review.json")))["crops"]
    persons = set(os.listdir(os.path.join(REF, "faces")))
    root = os.path.join(REF, "gallery_ads")
    if os.path.isdir(root):
        shutil.rmtree(root)
    os.makedirs(root, exist_ok=True)
    n = 0
    for r in review:
        lab = r.get("human_label")
        if lab in persons and not r.get("quality") and r.get("label_source") in ("human", "caption"):
            _save_region(
                os.path.join(META, r["source"]),
                r["box"],
                os.path.join(root, lab),
                r["crop_id"],
                dict(ad_id=r["ad_id"], label_source=r["label_source"], library_url=r.get("library_url")),
            )
            n += 1
    print(f"gallery_ads: {n} human-confirmed crops")
    return n


def autogallery() -> int:
    """Stratum-a crops whose text names P and whose region instance-matches a Commons photo of P with
    at least AUTO_MIN_INLIERS -> gallery_auto/P/. Strict and one round only (no chaining)."""
    index = json.load(open(os.path.join(FACES_META, "index.json")))
    gal = _gallery_from([f for f in fm.gallery_files() if f[1] in ("commons", "ad_human", "negative")])
    root = os.path.join(REF, "gallery_auto")
    if os.path.isdir(root):
        shutil.rmtree(root)
    n = 0
    for r in index:
        if r["stratum"] != "a" or not r["persons_text"]:
            continue
        grey, box = _crop_query(r)
        hit, _ = gal.identify_instance(fm.query_features(grey, box), min_inliers=fm.AUTO_MIN_INLIERS)
        if hit and hit["value"] in r["persons_text"]:
            _save_region(
                os.path.join(META, r["source"]),
                r["box"],
                os.path.join(root, hit["value"]),
                r["crop_id"],
                dict(ad_id=r["ad_id"], matched=hit["reference"], inliers=hit["inliers"]),
            )
            n += 1
    print(f"gallery_auto: {n} crops added")
    return n


def _crop_query(r: dict):
    """Grey ad image (as analysed) and the crop's face box scaled into it."""
    rgb = rgb_of(os.path.join(META, r["source"]))
    grey = grey_of(rgb)
    s = grey.shape[1] / rgb.shape[1]
    return grey, tuple(int(round(v * s)) for v in r["box"])


# ---------------------------------------------------------------- real Meta crops


def meta(out: str | None = None) -> None:
    index = json.load(open(os.path.join(FACES_META, "index.json")))
    gal = fm.gallery()
    print("gallery entries:", collections.Counter(e["kind"] for e in gal.entries))
    preds = {}
    t0 = time.time()
    for r in index:
        grey, box = _crop_query(r)
        hit = fm.identify_face(gal, grey, box)
        if hit and hit["method"] == "appearance" and hit["value"] not in (r["persons_text"] or []):
            hit = None  # text gate (the ad's text/OCR persons)
        preds[r["crop_id"]] = (
            dict(
                person=hit["value"],
                prob=1.0,
                method=hit["method"],
                reference=hit.get("reference"),
                inliers=hit.get("inliers"),
            )
            if hit
            else dict(person=None, prob=0.0)
        )
    dt = time.time() - t0
    out = out or os.path.join(FACES_META, "predictions_face_match.json")
    json.dump(preds, open(out, "w"), indent=1)
    by = collections.defaultdict(collections.Counter)
    for r in index:
        p = preds[r["crop_id"]]
        s = by[r["stratum"]]
        s["crops"] += 1
        if p["person"]:
            s["named"] += 1
            s["by_" + p["method"]] += 1
            if r["stratum"] == "a":
                s["agrees_text" if p["person"] in r["persons_text"] else "disagrees_text"] += 1
    for k in sorted(by):
        print(k, dict(by[k]))
    print("names:", collections.Counter(p["person"] for p in preds.values() if p["person"]))
    print(f"{dt / len(index):.3f}s per crop -> {out}")


def pairs() -> None:
    """Different faces in the same ad image share background and overlays: a match between them is false."""
    index = json.load(open(os.path.join(FACES_META, "index.json")))
    by_src = collections.defaultdict(list)
    for r in index:
        by_src[r["source"]].append(r)
    multi = [v for v in by_src.values() if len(v) >= 2]
    n = false = 0
    worst = []
    for rs in multi:
        grey, _ = _crop_query(rs[0])
        s = grey.shape[1] / rgb_of(os.path.join(META, rs[0]["source"])).shape[1]
        boxes = [tuple(int(round(v * s)) for v in r["box"]) for r in rs]
        ents = []
        for i, b in enumerate(boxes):
            reg, fb = fm.region(grey, b)
            ents.append(
                dict(
                    person=f"face{i}",
                    kind="ad_auto",
                    rel=rs[i]["crop_id"],
                    box=b,
                    feat=fm.features(reg, fb),
                    aligned=None,
                )
            )
        for i, b in enumerate(boxes):
            others = fm.Gallery([e for j, e in enumerate(ents) if j != i])
            if not others.entries:
                continue
            ms = others.match(fm.query_features(grey, b))
            n += 1
            ok = [m for m in ms if fm.plausible(m)]
            false += bool(ok)
            if ms:
                worst.append(
                    (ms[0]["inliers"], ms[0]["face_inliers"], rs[i]["crop_id"], ms[0]["reference"], fm.plausible(ms[0]))
                )
    worst.sort(reverse=True)
    print(f"{n} queries over {len(multi)} multi-face images, plausible matches between different faces: {false}")
    for w in worst[:10]:
        print("  ", w)


def _crop_features(r: dict):
    grey, box = _crop_query(r)
    reg, fb = fm.region(grey, box)
    return r["crop_id"], fm.features(reg, fb), fm.query_features(grey, box)


def reuse() -> None:
    """Instance matches between crops of DIFFERENT ad images (the same photo reused): candidates by FLANN
    votes over all crops, verified with match_pair + plausible. Shows how far one confirmed crop in
    gallery_ads would carry, and which text-named persons share a photo."""
    from concurrent.futures import ProcessPoolExecutor

    index = json.load(open(os.path.join(FACES_META, "index.json")))
    by_id = {r["crop_id"]: r for r in index}
    with ProcessPoolExecutor() as ex:
        feats = {cid: (f, qs) for cid, f, qs in ex.map(_crop_features, index, chunksize=8) if f}
    ids = list(feats)
    des = np.vstack([feats[c][0]["des"] for c in ids]).astype(np.float32)
    owner = np.concatenate([np.full(len(feats[c][0]["des"]), i) for i, c in enumerate(ids)])
    flann = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=64))
    flann.add([des])
    flann.train()
    parent = list(range(len(ids)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    edges = []
    for i, c in enumerate(ids):
        src = by_id[c]["source"]
        for q in feats[c][1]:
            votes = collections.Counter()
            for ms in flann.knnMatch(q["des"], k=6):
                for m in ms[1:]:
                    j = int(owner[m.trainIdx])
                    if j != i and by_id[ids[j]]["source"] != src and m.distance < 0.8 * ms[-1].distance:
                        votes[j] += 1
            for j, v in votes.most_common(5):
                if v < fm.MIN_FACE_INLIERS:
                    break
                m = fm.match_pair(q, feats[ids[j]][0])
                if fm.plausible(m):
                    edges.append((c, ids[j], m["inliers"]))
                    parent[find(i)] = find(j)
    clusters = collections.defaultdict(list)
    for i, c in enumerate(ids):
        clusters[find(i)].append(c)
    multi = [v for v in clusters.values() if len(v) > 1]
    in_multi = sum(len(v) for v in multi)
    print(
        f"{len(ids)} crops, {len(edges)} verified cross-image matches, {len(multi)} reuse clusters covering {in_multi} crops"
    )
    print("cluster sizes:", sorted((len(v) for v in multi), reverse=True)[:25])
    with_a = 0
    gain = collections.Counter()
    conflict = 0
    for v in multi:
        names = set()
        for c in v:
            names |= set(by_id[c]["persons_text"])
        strata = collections.Counter(by_id[c]["stratum"] for c in v)
        if names:
            with_a += 1
            gain[tuple(sorted(names))] += strata["b"] + strata["c"]
            conflict += len(names) > 1
    print(
        f"clusters with a text-named crop: {with_a}; b/c crops in them (would inherit a confirmed name): {dict(gain)}"
    )
    print(f"clusters whose ads name different persons: {conflict}")
    json.dump(dict(edges=edges, clusters=multi), open(os.path.join(FACES_META, "reuse_clusters.json"), "w"), indent=1)


def timing(n: int = 40) -> None:
    index = json.load(open(os.path.join(FACES_META, "index.json")))
    srcs = sorted({r["source"] for r in index})
    random.Random(1).shuffle(srcs)
    fm.gallery()
    t0 = time.time()
    for s in srcs[:n]:
        grey = idf.load_grey(os.path.join(META, s))
        fm.analyse_faces(grey)
    print(f"{(time.time() - t0) / n:.3f}s per image ({n} ad images, detection + instance + appearance)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "calibrate"
    if cmd == "calibrate":
        calibrate()
    elif cmd == "gallery":
        sync_gallery_ads()
    elif cmd == "autogallery":
        autogallery()
    elif cmd == "meta":
        meta(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "pairs":
        pairs()
    elif cmd == "reuse":
        reuse()
    elif cmd == "timing":
        timing(int(sys.argv[2]) if len(sys.argv) > 2 else 40)
    else:
        raise SystemExit(__doc__)
