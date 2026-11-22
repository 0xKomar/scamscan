"""Accuracy of face and logo identification (ftf/extractor/identify.py) on the reference base.

  python -I eval/identify_eval.py faces            held-out + leave-one-out + negatives, threshold sweep
  python -I eval/identify_eval.py logos            synthetic composites (logo pasted on logo-free photos)
  python -I eval/identify_eval.py meta [N] [OUT]   run on N Meta Ad Library images, write hits to OUT (JSON)

Everything runs locally on data/reference/ (scripts/build_reference.py) and data/eval/meta_pl/.
"""

from __future__ import annotations

import glob
import io
import json
import os
import random
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ftf.extractor import identify as idf

REF = idf.REFERENCE_DIR
SWEEP = [(s, m) for s in (0.0, 0.04, 0.06, 0.08, 0.10, 0.12) for m in (55.0, 60.0, 65.0, 70.0, 1e9)]


def crops(sub: str) -> list[tuple[str, str, np.ndarray | None]]:
    out = []
    for key, path in idf._files(sub):
        try:
            out.append((key, path, idf.reference_face(path)))
        except Exception:
            out.append((key, path, None))
    return out


def tally(results, min_score, max_dist):
    """results: (true key or None, distances dict). Returns correct, wrong, none, total."""
    c = w = n = 0
    for truth, d in results:
        if len(d) < 2:
            n += 1
            continue
        (k1, d1), (_, d2) = sorted(d.items(), key=lambda kv: kv[1])[:2]
        if k1 != idf.BACKGROUND and 1 - d1 / d2 >= min_score and d1 <= max_dist:
            if k1 == truth:
                c += 1
            else:
                w += 1
        else:
            n += 1
    return c, w, n, len(results)


def faces() -> None:
    base = [(k, p, c) for k, p, c in crops("faces") if c is not None]
    held = crops("faces_heldout")
    neg = crops("negatives")
    print(
        f"base: {len(base)} faces of {len({k for k, _, _ in base})} people; held-out photos {len(held)}; "
        f"negative photos {len(neg)} of {len({k for k, _, _ in neg})} people"
    )
    bg = [(idf.BACKGROUND, p, c) for _, p, c in neg if c is not None]

    def model_of(items):
        return idf.FaceModel([c for _, _, c in items], [k for k, _, _ in items])

    model = model_of(base + bg)
    r_held = [(k, model.distances(c) if c is not None else {}) for k, _, c in held]
    # negatives: background without the tested person (leave-one-person-out)
    r_neg = []
    for person in sorted({k for k, _, _ in neg}):
        m = model_of(base + [(idf.BACKGROUND, p, c) for k, p, c in neg if c is not None and k != person])
        r_neg += [(None, m.distances(c)) for k, _, c in neg if k == person and c is not None]
    r_loo = []
    for i, (k, _, c) in enumerate(base):
        rest = [b for j, b in enumerate(base) if j != i]
        if sum(1 for kk, _, _ in rest if kk == k) == 0:
            continue
        r_loo.append((k, model_of(rest + bg).distances(c)))
    print(
        f"faces detected: held-out {sum(1 for _, _, c in held if c is not None)}/{len(held)}, "
        f"negatives {sum(1 for _, _, c in neg if c is not None)}/{len(neg)}"
    )
    print("min_score max_dist | held-out P R (correct/wrong/total) | LOO P R | negatives FP")
    for s, m in SWEEP:
        row = []
        for res in (r_held, r_loo):
            c, w, n, t = tally(res, s, m)
            row.append(f"{c / max(c + w, 1):.2f} {c / max(t, 1):.2f} ({c}/{w}/{t})")
        c, w, n, t = tally(r_neg, s, m)
        mark = " <- default" if (s, m) == (idf.FACE_MIN_SCORE, idf.FACE_MAX_DIST) else ""
        print(f"{s:.2f} {m:g} | {row[0]} | {row[1]} | {w}/{t}{mark}")
    # distance distributions, for calibrating FACE_MAX_DIST
    same = [d[k] for k, d in r_loo + r_held if d and k in d]
    other = [v for k, d in r_loo + r_held for kk, v in d.items() if kk not in (k, idf.BACKGROUND)]
    negd = [min(v for kk, v in d.items() if kk != idf.BACKGROUND) for _, d in r_neg if d]
    for name, xs in (("same person", same), ("other person", other), ("negative (nearest)", negd)):
        if xs:
            print(
                f"{name}: distance median {np.median(xs):.1f}, p10 {np.percentile(xs, 10):.1f}, "
                f"p90 {np.percentile(xs, 90):.1f}"
            )


def _jpeg(img):
    from PIL import Image

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=70)
    return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")


def logos(seed: int = 7) -> None:
    from PIL import Image

    rng = random.Random(seed)
    model = idf.logo_model()
    backgrounds = [p for _, p in idf._files("negatives")] + [p for _, p in idf._files("faces_heldout")]
    files = idf._files("logos")
    hit = wrong = total = bg_fp = 0
    per = {}
    for bgp in backgrounds:
        bg = Image.open(bgp).convert("RGB")
        bg = bg.resize((1080, round(bg.height * 1080 / bg.width)))  # feed ad width
        res = model.find(idf.load_grey(bg))
        bg_fp += len(res)
        for key, lp in rng.sample(files, 3):
            logo = Image.open(lp).convert("RGBA")
            scale = rng.uniform(0.15, 0.40) * bg.width / logo.width
            logo = logo.resize((max(8, int(logo.width * scale)), max(8, int(logo.height * scale))))
            logo = logo.rotate(rng.uniform(-6, 6), expand=True, resample=Image.BICUBIC)
            canvas = bg.copy()
            x = rng.randint(0, max(0, canvas.width - logo.width))
            y = rng.randint(0, max(0, canvas.height - logo.height))
            canvas.paste(logo, (x, y), logo)
            found = model.find(idf.load_grey(_jpeg(canvas)))
            total += 1
            ok = any(f["value"] == key for f in found)
            hit += ok
            wrong += sum(1 for f in found if f["value"] != key)
            per.setdefault(key, [0, 0])
            per[key][0] += ok
            per[key][1] += 1
    print(
        f"composites {total}: recall {hit / max(total, 1):.2f} ({hit}), wrong-brand hits {wrong}; "
        f"hits on {len(backgrounds)} logo-free photos: {bg_fp}"
    )
    print("per brand:", ", ".join(f"{k} {a}/{b}" for k, (a, b) in sorted(per.items())))


def meta(n: int = 300, out: str | None = None, seed: int = 1) -> None:
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "eval", "meta_pl")
    recs = []
    for f in sorted(glob.glob(os.path.join(root, "features", "*.json"))):
        with open(f, encoding="utf-8") as fh:
            r = json.load(fh)
        srcs = [v["source"] for v in r.get("visual_hashes") or [] if v.get("source")]
        srcs = [s for s in srcs if os.path.exists(os.path.join(root, s))]
        if srcs:
            recs.append((r["id"], srcs[0]))
    random.Random(seed).shuffle(recs)
    hits = []
    faces = logos_n = 0
    for rid, src in recs[:n]:
        res = idf.analyse_image(os.path.join(root, src))
        faces += len(res["faces"])
        logos_n += len(res["logos"])
        if res["faces"] or res["logos"]:
            hits.append(dict(id=rid, source=src, **res))
    print(
        f"{min(n, len(recs))} ads: {sum(1 for h in hits if h['faces'])} with a named face ({faces} faces), "
        f"{sum(1 for h in hits if h['logos'])} with a logo ({logos_n} logos)"
    )
    from collections import Counter

    print("faces:", dict(Counter(f["value"] for h in hits for f in h["faces"])))
    print("logos:", dict(Counter(f["value"] for h in hits for f in h["logos"])))
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(hits, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "faces"
    if what == "faces":
        faces()
    elif what == "logos":
        logos()
    elif what == "meta":
        meta(int(sys.argv[2]) if len(sys.argv) > 2 else 300, sys.argv[3] if len(sys.argv) > 3 else None)
