"""Face crops from public Meta Ad Library images, split into strata, plus a review worksheet.

  python -I eval/face_crops.py detect        Haar faces in every ad image -> data/eval/faces_meta/crops/ + index.json
  python -I eval/face_crops.py strata        per-ad strata (a/b/c) and face counts -> strata.json
  python -I eval/face_crops.py sheet [N]     balanced sample (N per stratum, default 40) -> review.json + review.html

Strata (per ad, from the ad copy and the OCR of its images, via ftf.narrative.narrative_features):
  a  text or OCR names a reference person (person_ref)
  b  no reference person named, ordinary amount of ad copy
  c  no reference person named and little ad copy (< LITTLE_TEXT characters of body/titles/link descriptions)

Classical detection only (OpenCV Haar frontal face, alt2), no neural models. Videos are skipped.
Everything stays under data/ (gitignored). Identities are never filled in here: human_label is left
for a person; quality flags (illustration, tiny, ...) may be set by viewing the crop.
"""

from __future__ import annotations

import collections
import glob
import html
import json
import os
import random
import sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

META = os.path.join(HERE, "data", "eval", "meta_pl")
OUT = os.path.join(HERE, "data", "eval", "faces_meta")
CROPS = os.path.join(OUT, "crops")
THUMBS = os.path.join(OUT, "thumbs")
MIN_SIDE = 60  # px of the face box in the original image
MAX_SIDE = 1600
MARGIN = 0.25
LITTLE_TEXT = 60
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")


def ads() -> list[dict]:
    out = []
    for f in sorted(glob.glob(os.path.join(META, "features", "*.json"))):
        d = json.load(open(f))
        imgs = [h["source"] for h in d.get("visual_hashes") or [] if h["source"].lower().endswith(IMAGE_EXT)]
        if imgs:
            out.append(dict(d, _images=imgs))
    return out


def ad_copy(d: dict) -> str:
    a = d.get("ad") or {}
    return "\n".join((a.get("body") or []) + (a.get("titles") or []) + (a.get("link_descriptions") or [])).strip()


# ---------------------------------------------------------------- detection


def _detect(rel: str) -> list[dict]:
    import cv2
    import numpy as np
    from PIL import Image

    path = os.path.join(META, rel)
    try:
        im = Image.open(path)
        im.load()
        rgb = np.asarray(im.convert("RGB"))
    except Exception:
        return []
    h0, w0 = rgb.shape[:2]
    s = min(1.0, MAX_SIDE / max(h0, w0))
    grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if s < 1:
        grey = cv2.resize(grey, (round(w0 * s), round(h0 * s)), interpolation=cv2.INTER_AREA)
    casc = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_alt2.xml"))
    m = max(24, int(MIN_SIDE * s))
    boxes = casc.detectMultiScale(cv2.equalizeHist(grey), scaleFactor=1.1, minNeighbors=5, minSize=(m, m))
    out = []
    stem = os.path.splitext(os.path.basename(rel))[0]
    for i, (x, y, w, h) in enumerate(boxes if len(boxes) else []):
        x, y, w, h = (int(round(v / s)) for v in (x, y, w, h))
        if min(w, h) < MIN_SIDE:
            continue
        mx, my = int(w * MARGIN), int(h * MARGIN)
        x0, y0, x1, y1 = max(0, x - mx), max(0, y - my), min(w0, x + w + mx), min(h0, y + h + my)
        cid = f"{stem}_{i}"
        Image.fromarray(rgb[y0:y1, x0:x1]).save(os.path.join(CROPS, cid + ".jpg"), quality=90)
        out.append(dict(crop_id=cid, crop=f"crops/{cid}.jpg", source=rel, box=[x, y, w, h], size=int(min(w, h)),
                        image_size=[w0, h0]))
    return out


def dedupe(index: list[dict]) -> list[dict]:
    """Media files are named by content hash, so the same file in two runs gives the same crop_id: merge them."""
    out: dict[str, dict] = {}
    for r in index:
        if r["crop_id"] in out:
            o = out[r["crop_id"]]
            o["ad_ids"] = sorted(set(o["ad_ids"]) | set(r["ad_ids"]))
            o.setdefault("also_sources", []).append(r["source"])
        else:
            out[r["crop_id"]] = r
    return list(out.values())


def detect() -> None:
    os.makedirs(CROPS, exist_ok=True)
    all_ads = ads()
    owners: dict[str, list[str]] = collections.defaultdict(list)
    for d in all_ads:
        for rel in d["_images"]:
            owners[rel].append(d["id"])
    images = sorted(owners)
    with ProcessPoolExecutor() as ex:
        res = list(ex.map(_detect, images, chunksize=16))
    index = dedupe([dict(f, ad_id=owners[rel][0], ad_ids=owners[rel]) for rel, faces in zip(images, res) for f in faces])
    json.dump(index, open(os.path.join(OUT, "index.json"), "w"), indent=1)
    print(f"{len(all_ads)} ads with images, {len(images)} distinct images, {len(index)} face crops "
          f"in {len({r['source'] for r in index})} images")


# ---------------------------------------------------------------- strata


def strata() -> dict:
    from ftf.narrative import narrative_features

    index = json.load(open(os.path.join(OUT, "index.json")))
    faces_by_image = collections.Counter(src for r in index for src in [r["source"], *r.get("also_sources", [])])
    per_ad = {}
    for d in ads():
        copy = ad_copy(d)
        text_p = narrative_features(d.get("title") or "", copy).get("person_ref", set())
        all_p = narrative_features(d.get("title") or "", f"{copy}\n{d.get('ocr_text') or ''}").get("person_ref", set())
        stratum = "a" if all_p else ("c" if len(copy) < LITTLE_TEXT else "b")
        per_ad[d["id"]] = dict(
            stratum=stratum,
            persons=sorted(all_p),
            persons_from_ocr_only=sorted(all_p - text_p),
            copy_len=len(copy),
            n_images=len(d["_images"]),
            n_faces=sum(faces_by_image[r] for r in d["_images"]),
        )
    summary = {}
    for s in "abc":
        rows = [v for v in per_ad.values() if v["stratum"] == s]
        summary[s] = dict(
            ads=len(rows),
            ads_with_face=sum(1 for v in rows if v["n_faces"]),
            faces=sum(v["n_faces"] for v in rows),
        )
    # crops: stratum of the strongest owning ad (a > b > c)
    for r in index:
        st = sorted(per_ad[a]["stratum"] for a in r["ad_ids"] if a in per_ad)
        r["stratum"] = st[0] if st else "b"
        r["persons_text"] = sorted({p for a in r["ad_ids"] if a in per_ad for p in per_ad[a]["persons"]})
    summary["crops_per_stratum"] = dict(collections.Counter(r["stratum"] for r in index))
    persons = collections.Counter(p for v in per_ad.values() for p in v["persons"])
    summary["ads_per_named_person"] = dict(persons.most_common())
    json.dump(dict(summary=summary, ads=per_ad), open(os.path.join(OUT, "strata.json"), "w"), indent=1)
    json.dump(index, open(os.path.join(OUT, "index.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))
    return summary


# ---------------------------------------------------------------- worksheet


def _thumb(rel: str) -> str:
    from PIL import Image

    os.makedirs(THUMBS, exist_ok=True)
    name = os.path.splitext(os.path.basename(rel))[0] + ".jpg"
    dst = os.path.join(THUMBS, name)
    if not os.path.exists(dst):
        im = Image.open(os.path.join(META, rel)).convert("RGB")
        im.thumbnail((360, 360))
        im.save(dst, quality=85)
    return f"thumbs/{name}"


def sheet(n: int = 40, seed: int = 7) -> None:
    index = json.load(open(os.path.join(OUT, "index.json")))
    feats = {d["id"]: d for d in ads()}
    rng = random.Random(seed)
    sample = []
    for s in "abc":
        pool = [r for r in index if r["stratum"] == s]
        # bigger faces first get a better chance, but keep variety: one crop per source image
        seen, uniq = set(), []
        for r in sorted(pool, key=lambda r: rng.random()):
            if r["source"] not in seen:
                seen.add(r["source"])
                uniq.append(r)
        pick = uniq[:n]
        if len(pick) < n:
            rest = [r for r in pool if r not in pick]
            pick += rng.sample(rest, min(n - len(pick), len(rest)))
        sample += pick
    old = {}
    rp = os.path.join(OUT, "review.json")
    if os.path.exists(rp):  # keep labels already filled in
        old = {r["crop_id"]: r for r in json.load(open(rp))["crops"]}
    rows = []
    for r in sample:
        d = feats.get(r["ad_id"], {})
        copy = ad_copy(d)
        o = old.get(r["crop_id"], {})
        rows.append(dict(
            crop_id=r["crop_id"], stratum=r["stratum"], crop=r["crop"], thumb=_thumb(r["source"]),
            source=r["source"], ad_id=r["ad_id"], ad_ids=r["ad_ids"], box=r["box"], size=r["size"],
            library_url=(d.get("ad") or {}).get("library_url"),
            text_snippet=(copy or d.get("title") or "")[:300],
            ocr_snippet=(d.get("ocr_text") or "")[:200],
            persons_text=r["persons_text"],
            quality=o.get("quality"),  # None = looks like a real photo; else illustration/cartoon/ai/tiny/not_face
            human_label=o.get("human_label"),  # person key | "none" | "unsure"; null = not reviewed yet
            label_source=o.get("label_source"),  # "human" | "caption"
            identifier=o.get("identifier"),
        ))
    doc = dict(
        instructions=(
            "Fill human_label per crop: a person key from config/narrative_pl.toml [persons] if you recognise "
            "that person, 'none' if it is somebody not in the reference base, 'unsure' otherwise; set "
            "label_source to 'human' (or 'caption' when the name is printed right under the photo). quality: "
            "null for a real photo of a face, else illustration / cartoon / ai / tiny / not_face."
        ),
        crops=rows,
    )
    json.dump(doc, open(rp, "w"), indent=1, ensure_ascii=False)
    write_html(rows)
    print(f"{len(rows)} crops -> {rp}")


def write_html(rows: list[dict]) -> None:
    e = html.escape
    trs = []
    for r in rows:
        trs.append(
            f"<tr class='s{r['stratum']}'><td>{e(r['crop_id'])}<br><b>{r['stratum']}</b> · {r['size']}px"
            f"{'<br><i>' + e(r['quality']) + '</i>' if r.get('quality') else ''}</td>"
            f"<td><img class=crop src='{e(r['crop'])}'></td>"
            f"<td><a href='{e(r['library_url'] or '')}'><img class=thumb src='{e(r['thumb'])}'></a></td>"
            f"<td class=txt>{e(r['text_snippet'])}<hr><small>OCR: {e(r['ocr_snippet'])}</small></td>"
            f"<td>{e(', '.join(r['persons_text'])) or '—'}</td>"
            f"<td>{e(str(r.get('identifier') or ''))}</td>"
            f"<td>{e(str(r.get('human_label') or ''))}</td></tr>"
        )
    page = f"""<!doctype html><meta charset=utf-8><title>Face review: Meta ads</title>
<style>
body{{font:13px system-ui,sans-serif;margin:16px;background:#fff;color:#111}}
table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid #ccc;padding:4px;vertical-align:top}}
th{{position:sticky;top:0;background:#eee}} img.crop{{max-width:140px;max-height:140px}}
img.thumb{{max-width:220px;max-height:220px}} td.txt{{max-width:360px;white-space:pre-wrap}}
tr.sa td:first-child{{background:#e7f0ff}} tr.sb td:first-child{{background:#f3f3f3}} tr.sc td:first-child{{background:#fff4e0}}
</style>
<h1>Face review: {len(rows)} crops from public Meta Ad Library ads</h1>
<p>Strata: <b>a</b> text/OCR names a reference person · <b>b</b> no person named · <b>c</b> no person named, little ad copy.
Labels go into review.json (human_label: person key / none / unsure). Identities are never filled in automatically.</p>
<table><tr><th>crop</th><th>face</th><th>full image</th><th>ad text</th><th>named in text</th><th>identifier</th><th>human label</th></tr>
{''.join(trs)}</table>"""
    open(os.path.join(OUT, "review.html"), "w").write(page)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("detect", "all"):
        detect()
    if cmd in ("strata", "all"):
        strata()
    if cmd in ("sheet", "all"):
        sheet(int(sys.argv[2]) if len(sys.argv) > 2 else 40)
