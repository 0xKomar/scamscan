"""Format robustness on real files: each organizer material cut down to ONE input type.

  .venv/bin/python -I eval/modality_check.py --data ../do_udostępnienia --work <scratch dir> \
      [--base out/features_ocr] [--rdap FILE]

For every material folder, single-type copies are made (in --work, never in the repo):
  screenshot  top-level images only (png/jpg/webp next to the page, not inside *_files)
  har         the .har file(s) only
  html        the saved page (.html/.pobrane) with its *_files folder, no HAR
  video       the video file(s) only
Each copy is extracted with ftf.extract and assigned at campaign level against the base corpus
WITHOUT its own original. Expected: attach to the group holding the original's campaign mates
(eval/truth.json, manual), or "new" when the original's campaign has no other material.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from ftf.graph import Config, Corpus, assign, build_graph, load_items, merge_visual_hashes  # noqa: E402

IMG = (".png", ".jpg", ".jpeg", ".webp")
VID = (".mp4", ".mov", ".webm", ".ts", ".m3u8")
PAGE = (".html", ".htm", ".pobrane", ".mhtml")


def variants(item_dir: str) -> dict[str, list[str]]:
    top = sorted(os.listdir(item_dir))
    out = collections.defaultdict(list)
    for name in top:
        p = os.path.join(item_dir, name)
        low = name.lower()
        if os.path.isdir(p):
            if low.endswith("_files"):
                out["html"].append(p)
            continue
        if low.endswith(IMG):
            out["screenshot"].append(p)
        elif low.endswith(".har"):
            out["har"].append(p)
        elif low.endswith(VID):
            out["video"].append(p)
        elif low.endswith(PAGE):
            out["html"].append(p)
    if not any(p.lower().endswith(PAGE) for p in out.get("html", [])):
        out.pop("html", None)
    return out


def item_dirs(data: str) -> dict[str, str]:
    """Material id -> folder: a folder is a material when it holds files (61 has strona_* subfolders)."""
    res = {}
    for root, dirs, files in os.walk(data):
        rel = os.path.relpath(root, data)
        if rel == "." or "_files" in rel:
            continue
        if any(not f.startswith(".") for f in files):
            res[rel] = root
            dirs[:] = [d for d in dirs if d.lower().endswith("_files")]
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--base", default=os.path.join(HERE, "out", "features_ocr"))
    ap.add_argument("--config", default=os.path.join(HERE, "config", "relations.toml"))
    ap.add_argument("--truth", default=os.path.join(HERE, "eval", "truth.json"))
    a = ap.parse_args()
    truth = json.loads(Path(a.truth).read_text(encoding="utf-8"))["campaign"]["manual"]
    mats = {k: v for k, v in item_dirs(a.data).items() if k in truth}
    mod_root = os.path.join(a.work, "materials")
    shutil.rmtree(mod_root, ignore_errors=True)
    plan = []
    for iid, d in mats.items():
        for mod, paths in variants(d).items():
            vid = f"{iid.replace('/', '__')}__{mod}"
            dst = os.path.join(mod_root, vid)
            os.makedirs(dst)
            for p in paths:
                (shutil.copytree if os.path.isdir(p) else shutil.copy2)(p, os.path.join(dst, os.path.basename(p)))
            plan.append((iid, mod, vid))
    feats = os.path.join(a.work, "features")
    shutil.rmtree(feats, ignore_errors=True)
    subprocess.run(
        [sys.executable, "-I", "-m", "ftf.extract", "--data", mod_root, "--out", feats, "--jobs", "4"],
        cwd=HERE,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    variants_items = {it.id: it for it in load_items(feats)}
    base_items = load_items(a.base)
    cfg = Config.load(a.config)
    rows, score = [], collections.Counter()
    for iid, mod, vid in plan:
        it = variants_items.get(vid)
        if it is None:
            rows.append((iid, mod, "not extracted", "-", "-"))
            score[(mod, "fail")] += 1
            continue
        items = [x for x in base_items if x.id != iid and not x.id.startswith(iid + "/")] + [it]
        import copy

        items = copy.deepcopy(items)
        merge_visual_hashes(items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12))
        corpus = Corpus(items, cfg)
        g = build_graph(corpus, "campaign", ids=[x.id for x in items if x.id != vid])
        res = assign(vid, g)
        mates = {m for m, c in truth.items() if c == truth[iid] and m != iid}
        if res.decision == "new":
            ok = not mates
            got = "new"
        else:
            members = set(res.group or [])
            # right group = it holds the original's campaign mates and no material of another campaign
            ok = bool(mates) and bool(members & mates) and all(truth.get(m, truth[iid]) == truth[iid] for m in members)
            got = f"{res.decision} {res.score:.2f} -> {','.join(sorted(members))[:40]}"
        n_types = len(it.features)
        rows.append((iid, mod, got, "ok" if ok else "WRONG", n_types))
        score[(mod, "ok" if ok else "wrong")] += 1
    print("| material | input only | decision | verdict | feature types |\n|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(str(x) for x in r) + " |")
    print()
    for mod in ("screenshot", "har", "html", "video"):
        ok, wr, fl = score[(mod, "ok")], score[(mod, "wrong")], score[(mod, "fail")]
        if ok + wr + fl:
            print(f"{mod}: {ok}/{ok + wr + fl} correct")


if __name__ == "__main__":
    main()
