"""Classify the links the engine made between PhreshPhish pages (output of datasets_eval.py).

  .venv/bin/python -I eval/datasets_pp_links.py RESULT.json FEATURES_DIR [--level campaign]

PhreshPhish has no campaign labels, so links are sorted into classes:
  benign-benign same site      fine (two pages of one site)
  benign-benign other site     false link between unrelated sites (labelled benign by the dataset)
  benign-phish                 false link (a benign page joined to a phishing page)
  phish-phish same target      plausible (one kit or operator against one brand), not verified
  phish-phish other target     doubtful (a kit can serve several brands; target "other" is vague)
Per class: count, and which relation families created the links.
"""

import argparse
import collections
import glob
import json
import os


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("result")
    p.add_argument("features")
    p.add_argument("--level", action="append")
    a = p.parse_args()
    meta = {}
    for path in glob.glob(os.path.join(a.features, "*.json")):
        with open(path, encoding="utf-8") as fh:
            r = json.load(fh)
        meta[r["id"]] = (
            r["extra"].get("label"),
            r["extra"].get("target"),
            (r["features"].get("page_reg_domain") or [None])[0],
        )
    with open(a.result, encoding="utf-8") as fh:
        res = json.load(fh)
    for level in a.level or ["page", "campaign", "operator"]:
        lv = res["levels"][level]
        cls, fams = collections.Counter(), collections.defaultdict(collections.Counter)
        for e in lv["linked_edges"]:
            (la, ta, da), (lb, tb, db) = meta[e["a"]], meta[e["b"]]
            if la == lb == "benign":
                c = "benign-benign same site" if da == db else "benign-benign other site"
            elif la != lb:
                c = "benign-phish"
            else:
                c = "phish-phish same target" if ta == tb else "phish-phish other target"
            cls[c] += 1
            fams[c].update(e["families"])
        sizes = sorted((len(g["members"]) for g in lv["groups"]), reverse=True)
        print(
            f"{level}: {res['n_items']} pages, {len(lv['groups'])} groups (largest {sizes[:5]}), "
            f"{lv['n_linked_edges']} links"
        )
        for c in (
            "benign-benign same site",
            "benign-benign other site",
            "benign-phish",
            "phish-phish same target",
            "phish-phish other target",
        ):
            print(f"  {c}: {cls[c]}  {dict(fams[c].most_common(6))}")


if __name__ == "__main__":
    main()
