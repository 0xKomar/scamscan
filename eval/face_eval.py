"""Score face identification on public Meta Ad Library crops (worksheet from eval/face_crops.py).

  python -I eval/face_eval.py run [OUT]             run the identifier on every crop in index.json -> OUT
                                                    (default data/eval/faces_meta/predictions.json)
  python -I eval/face_eval.py score [PRED] [--min-prob P]
                                                    score predictions against review.json and the text strata

Predictions are a JSON object {crop_id: {"person": key or null, "prob": float}}. Any identifier can
produce that file; `run` builds it with ftf/extractor/face_api.py when present (expects a callable
`identify_crop(image) -> {"person", "prob"} | None` or `identify(image)`), else with
ftf/extractor/identify.py (Haar + LBPH, applied to the crop).

Reported:
  1. human-labelled crops (review.json human_label set, quality null): precision, recall, false names
       precision  = correct names / all names given
       recall     = correct names / crops labelled with a reference person
       false names = names given to crops labelled 'none' or labelled with a different person
     'unsure' crops are skipped; label_source 'caption' counts as a label.
  2. weak labels: agreement with persons named in the ad text/OCR (stratum a). A face name that is
     among the text-named persons counts as agreement; one that is not is a disagreement (which may
     be correct: another person in the picture, or a wrong name).
  3. coverage gain: ads in strata b/c (no reference person in the text) where the face names a
     person, i.e. what face identification adds beyond the text; also stratum-a ads where the face
     adds a person the text does not name.
"""

from __future__ import annotations

import collections
import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

OUT = os.path.join(HERE, "data", "eval", "faces_meta")
PRED = os.path.join(OUT, "predictions.json")


def _identifier():
    """A function crop_path -> {"person", "prob"} | None."""
    try:
        api = importlib.import_module("ftf.extractor.face_api")
        fn = getattr(api, "identify_crop", None) or getattr(api, "identify", None)
        if fn:
            from PIL import Image

            def run(path):
                r = fn(Image.open(path).convert("RGB"))
                if isinstance(r, list):
                    r = max(r, key=lambda x: x.get("prob", x.get("score", 0)), default=None)
                if not r:
                    return None
                return dict(person=r.get("person") or r.get("value"), prob=float(r.get("prob", r.get("score", 1.0))))

            return run, "face_api"
    except ImportError:
        pass
    from ftf.extractor import identify as idf

    fm = idf.face_model()
    if fm is None:
        raise SystemExit("no identifier: neither face_api nor an identify.py reference base")

    def run(path):
        g = idf.load_grey(path)
        faces = idf.detect_faces(g, min_side=32)
        best = None
        for f in faces:
            h = fm.identify(f["crop"])
            if h and (best is None or h["score"] > best["prob"]):
                best = dict(person=h["value"], prob=h["score"])
        return best

    return run, "identify.py"


def run(out: str = PRED) -> None:
    index = json.load(open(os.path.join(OUT, "index.json")))
    fn, name = _identifier()
    preds = {}
    for r in index:
        try:
            h = fn(os.path.join(OUT, r["crop"]))
        except Exception as e:  # keep going; record the failure
            h = dict(person=None, prob=0.0, error=str(e)[:200])
        preds[r["crop_id"]] = h or dict(person=None, prob=0.0)
    json.dump(preds, open(out, "w"), indent=1)
    named = sum(1 for p in preds.values() if p.get("person"))
    print(f"{name}: {len(preds)} crops, {named} named -> {out}")


def _name(p: dict | None, min_prob: float) -> str | None:
    if not p or not p.get("person") or p["person"] in ("none", "_other"):
        return None
    return p["person"] if float(p.get("prob") or 0) >= min_prob else None


def score(pred_path: str = PRED, min_prob: float = 0.0) -> dict:
    preds = json.load(open(pred_path))
    review = json.load(open(os.path.join(OUT, "review.json")))["crops"]
    index = json.load(open(os.path.join(OUT, "index.json")))
    rep: dict = dict(predictions=pred_path, min_prob=min_prob)

    # 1. human labels
    tp = fp_none = fp_other = fn = given = 0
    skipped = collections.Counter()
    errors = []
    for r in review:
        lab = r.get("human_label")
        if not lab:
            skipped["unlabelled"] += 1
            continue
        if lab == "unsure":
            skipped["unsure"] += 1
            continue
        if r.get("quality"):
            skipped["quality:" + r["quality"]] += 1
            continue
        if r["crop_id"] not in preds:
            skipped["no_prediction"] += 1
            continue
        name = _name(preds[r["crop_id"]], min_prob)
        given += bool(name)
        if lab == "none":
            if name:
                fp_none += 1
                errors.append((r["crop_id"], lab, name))
        elif name == lab:
            tp += 1
        else:
            fn += 1
            if name:
                fp_other += 1
                errors.append((r["crop_id"], lab, name))
    pos = tp + fn
    rep["human"] = dict(
        labelled=sum(1 for r in review if r.get("human_label") not in (None, "unsure") and not r.get("quality")),
        persons_labelled=pos,
        names_given=given,
        correct=tp,
        precision=round(tp / given, 3) if given else None,
        recall=round(tp / pos, 3) if pos else None,
        false_names=fp_none + fp_other,
        false_names_on_none=fp_none,
        false_names_wrong_person=fp_other,
        skipped=dict(skipped),
        errors=errors[:30],
    )

    # 2. weak labels from text (all crops, not only the worksheet)
    ad_info = json.load(open(os.path.join(OUT, "strata.json")))["ads"]
    by_ad: dict[str, dict] = {}
    agree = disagree = silent = 0
    for r in index:
        name = _name(preds.get(r["crop_id"]), min_prob)
        for ad in r["ad_ids"]:
            info = ad_info.get(ad, {})
            by_ad.setdefault(ad, dict(stratum=info.get("stratum"), text=set(info.get("persons") or []), face=set()))
            if name:
                by_ad[ad]["face"].add(name)
        if r.get("stratum") == "a":
            if not name:
                silent += 1
            elif name in (r.get("persons_text") or []):
                agree += 1
            else:
                disagree += 1
    rep["weak_text"] = dict(
        crops_in_a=agree + disagree + silent,
        named_and_agrees=agree,
        named_and_disagrees=disagree,
        not_named=silent,
        agreement=round(agree / (agree + disagree), 3) if agree + disagree else None,
    )
    ads_a_text = [a for a in by_ad.values() if a["stratum"] == "a"]
    rep["weak_text"]["ads_a_text_person_confirmed_by_face"] = sum(1 for a in ads_a_text if a["text"] & a["face"])
    rep["weak_text"]["ads_a_with_face"] = len(ads_a_text)

    # 3. coverage gain
    gain = collections.Counter()
    gain_ads = collections.Counter()
    extra_in_a = 0
    for ad, a in by_ad.items():
        new = a["face"] - a["text"]
        if not new:
            continue
        if a["stratum"] == "a":
            extra_in_a += 1
        gain_ads[a["stratum"]] += 1
        for p in new:
            gain[p] += 1
    rep["coverage_gain"] = dict(
        ads_with_face_by_stratum=dict(collections.Counter(a["stratum"] for a in by_ad.values())),
        ads_where_face_adds_person=dict(gain_ads),
        ads_b_c_gaining_person=gain_ads["b"] + gain_ads["c"],
        ads_a_gaining_extra_person=extra_in_a,
        persons_added=dict(gain.most_common()),
        note="unverified: multiply by human-label precision before quoting",
    )
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    return rep


if __name__ == "__main__":
    args = sys.argv[1:]
    mp = 0.0
    if "--min-prob" in args:
        i = args.index("--min-prob")
        mp = float(args[i + 1])
        del args[i : i + 2]
    cmd = args[0] if args else "score"
    if cmd == "run":
        run(args[1] if len(args) > 1 else PRED)
    else:
        score(args[1] if len(args) > 1 else PRED, mp)
