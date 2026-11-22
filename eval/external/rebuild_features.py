"""Rebuild the 113-item external evaluation set into $FTF_EVAL_DATA/external/features (default <repo>/data/eval).

  .venv/bin/python -I eval/external/rebuild_features.py [--cache DIR] [--organizer DIR]

- 13 organizer items: copied from out/features (ids "1", "2", "61/strona_1" ... -> 61__strona_1.json).
- 92 urlscan items listed in external/manifest.json: adapt_urlscan.py run on the cached public result page
  (<cache>/result_html/<uuid>.html.gz or .html) and screenshot (<cache>/screenshots/<uuid>.png).
  Default cache: data/eval/urlscan_pl/_cache, then external/urlscan_cache.  Read only; nothing is fetched.
- 8 direct captures (b4d/*) need the saved HTML (external/direct/), which adapt_direct.py converts.
Prints the coverage at the end.
"""

import argparse
import glob
import gzip
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "eval"))
sys.path.insert(0, HERE)
from eval_paths import eval_root  # noqa: E402

import adapt_urlscan as A  # noqa: E402


def read_html(dirs, uuid):
    for d in dirs:
        for ext, op in ((".html.gz", gzip.open), (".html", open)):
            p = os.path.join(d, "result_html", uuid + ext)
            if os.path.exists(p):
                with op(p, "rt", encoding="utf-8", errors="replace") as fh:
                    return fh.read(), os.path.join(d, "screenshots", uuid + ".png")
    return None, None


def main():
    E = os.path.join(eval_root(), "external")
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", action="append", default=[])
    ap.add_argument("--organizer", default=os.path.join(ROOT, "out", "features"))
    ap.add_argument("--out", default=os.path.join(E, "features"))
    a = ap.parse_args()
    caches = a.cache or [os.path.join(eval_root(), "urlscan_pl", "_cache"), os.path.join(E, "urlscan_cache")]
    os.makedirs(a.out, exist_ok=True)
    exp = json.load(open(os.path.join(E, "expected_grouping.json"), encoding="utf-8"))
    man = {it["id"]: it for it in json.load(open(os.path.join(E, "manifest.json"), encoding="utf-8"))}
    done, missing = [], []
    for kid in exp["known_ids"]:
        src = os.path.join(a.organizer, kid.replace("/", "__") + ".json")
        if os.path.exists(src):
            shutil.copy(src, os.path.join(a.out, os.path.basename(src)))
            done.append(kid)
        else:
            missing.append((kid, "organizer record not in " + a.organizer))
    for iid, lab in exp["items"].items():
        if lab["bucket"] == "known":
            continue
        it = man.get(iid)
        if not it or not it.get("uuid"):
            missing.append((iid, "direct capture, saved HTML lost" if iid.startswith("b4d/") else "urlscan uuid unknown"))
            continue
        h, shot = read_html(caches, it["uuid"])
        if h is None:
            missing.append((iid, "result page not cached: " + it["uuid"]))
            continue
        cap = A.parse_result_html(h)
        rec = A.features_from_capture(dict(it, bucket=lab["bucket"]), cap, shot)
        with open(os.path.join(a.out, iid.replace("/", "__") + ".json"), "w", encoding="utf-8") as fh:
            json.dump(rec, fh, indent=1, ensure_ascii=False)
        done.append(iid)
    n = len(exp["items"])
    print(f"rebuilt {len(done)}/{n} records into {a.out}")
    for iid, why in missing:
        print(f"  MISSING {iid}: {why}")
    with open(os.path.join(E, "coverage.json"), "w", encoding="utf-8") as fh:
        json.dump({"rebuilt": sorted(done), "missing": dict(missing), "total": n}, fh, indent=1)


if __name__ == "__main__":
    main()
