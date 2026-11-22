"""Check ftf.assess on a base/new split of an analysed sample against a truth file.

  python -I eval/assess_split.py --features out/features --new-ids 2,61/strona_2,14/save,14/capture,47 \
      [--truth eval/truth.json] [--level campaign] [--variant manual] [--out DIR] [--data RAW_ROOT]
  python -I eval/assess_split.py --synth DIR --features out/features      # synthetic variants (eval/synth.py)

Split mode: the feature records of --features are split into a base (all but --new-ids) and a new set;
ftf.assess runs on the two and every new item is scored against the truth labels:
  - its label has base members      -> expected attach to a campaign made of those members only;
  - its label has no base members   -> expected new, and new items sharing a label share a proposed group;
  - new items with different labels must not share a proposed group.

Synth mode: every original record is the base, the perturbed records of eval/synth.py are the new set;
the expected outcome comes from synth's manifest (attach to the origin's truth group, or new).

Feature records only: no raw material is copied or sent anywhere. Exit code 1 when any check fails.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from ftf.assess import assess  # noqa: E402
from ftf.extract import record_filename  # noqa: E402

DEFAULT_NEW = "2,61/strona_2,14/save,14/capture,47"


def load_records(d: str) -> dict[str, dict]:
    out = {}
    for name in sorted(os.listdir(d)):
        if name.endswith(".json"):
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                rec = json.load(fh)
            if isinstance(rec, dict) and "id" in rec and "features" in rec:
                out[rec["id"]] = rec
    return out


def write_records(recs: list[dict], d: str) -> None:
    os.makedirs(d, exist_ok=True)
    for r in recs:
        with open(os.path.join(d, record_filename(r["id"])), "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False)


def base_groups(res: dict, level: str) -> dict[str, list[str]]:
    lv = res["base"]["levels"][level]
    out = {g["id"]: g["members"] for g in lv["groups"]}
    out.update({f"solo:{s}": [s] for s in lv["singletons"]})
    return out


def check_split(res: dict, level: str, truth: dict[str, str], new_ids: list[str]) -> list[tuple[str, str, bool, str]]:
    groups = base_groups(res, level)
    rows = {r["item"]: r for r in res["rows"] if r["level"] == level}
    base_ids = [i for i in truth if i not in new_ids]
    checks = []
    for i in new_ids:
        r = rows[i]
        should = {j for j in base_ids if truth.get(j) == truth[i]}
        if should:
            members = set(groups.get(r.get("campaign_id") or "", []))
            ok = r["decision"] == "attach" and bool(members & should) and not (members - should)
            checks.append(
                (i, f"attach to {sorted(should)}", ok, f"{r['decision']} {r.get('campaign_id')} {sorted(members)}")
            )
        else:
            mates = [j for j in new_ids if j != i and truth.get(j) == truth[i]]
            pg = r.get("proposed_group")
            ok = r["decision"] == "new" and all(rows[m].get("proposed_group") == pg and pg for m in mates)
            exp = "new" + (f" with {mates} in one proposed group" if mates else "")
            checks.append((i, exp, ok, f"{r['decision']} proposed={pg}"))
    # different labels must not share a proposed group
    by_pg = collections.defaultdict(set)
    for i in new_ids:
        if rows[i].get("proposed_group"):
            by_pg[rows[i]["proposed_group"]].add(truth[i])
    for pg, labels in by_pg.items():
        checks.append((pg, "one truth label per proposed group", len(labels) == 1, f"labels {sorted(labels)}"))
    return checks


def check_synth(res: dict, level: str, truth: dict[str, str], manifest: list[dict]) -> list[tuple[str, str, bool, str]]:
    groups = base_groups(res, level)
    rows = {r["item"]: r for r in res["rows"] if r["level"] == level}
    checks = []
    for m in manifest:
        r = rows.get(m["id"])
        if r is None:
            checks.append((m["id"], m["expected"], False, "missing from results"))
            continue
        if m["expected"] == "new":
            ok = r["decision"] == "new"
        else:
            should = {j for j in truth if truth[j] == truth.get(m["origin"])}
            ok = r["decision"] == "attach" and bool(set(groups.get(r.get("campaign_id") or "", [])) & should)
        checks.append((m["id"], f"{m['op']}: {m['expected']}", ok, f"{r['decision']} {r.get('campaign_id')}"))
    return checks


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--features", required=True, help="feature records of the analysed sample")
    ap.add_argument("--new-ids", default=DEFAULT_NEW)
    ap.add_argument("--synth", help="output folder of eval/synth.py (records/ + manifest.json)")
    ap.add_argument("--truth", default=os.path.join(HERE, "eval", "truth.json"))
    ap.add_argument("--level", default="campaign")
    ap.add_argument("--variant", default="manual")
    ap.add_argument("--data", help="raw root the records point to (kit-agnostic features)")
    ap.add_argument("--rdap")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    with open(a.truth, encoding="utf-8") as fh:
        truth = json.load(fh)[a.level][a.variant]
    recs = load_records(a.features)
    out = a.out or tempfile.mkdtemp(prefix="assess_")
    work = os.path.join(out, "_split")
    shutil.rmtree(work, ignore_errors=True)
    t0 = time.time()
    if a.synth:
        with open(os.path.join(a.synth, "manifest.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
        manifest = manifest["items"] if isinstance(manifest, dict) else manifest
        write_records(list(recs.values()), os.path.join(work, "base"))
        res = assess(
            out,
            base_features=os.path.join(work, "base"),
            base_data=a.data,
            new_features=os.path.join(a.synth, "records"),
            levels=(a.level,),
            rdap=a.rdap,
        )
        checks = check_synth(res, a.level, truth, manifest)
    else:
        new_ids = [i for i in a.new_ids.split(",") if i]
        write_records([r for i, r in recs.items() if i not in new_ids], os.path.join(work, "base"))
        write_records([recs[i] for i in new_ids], os.path.join(work, "new"))
        res = assess(
            out,
            base_features=os.path.join(work, "base"),
            base_data=a.data,
            new_features=os.path.join(work, "new"),
            new_data=a.data,
            levels=(a.level,),
            rdap=a.rdap,
        )
        checks = check_split(res, a.level, truth, new_ids)
    secs = time.time() - t0
    by_kind = collections.Counter()
    for item, exp, ok, got in checks:
        kind = exp.split(":")[0] if a.synth else ("attach" if exp.startswith("attach") else exp.split(" ")[0])
        by_kind[(kind, ok)] += 1
        if not ok or not a.synth:
            print(f"{'OK ' if ok else 'BAD'} {item}: expected {exp}; got {got}")
    n_ok = sum(ok for _, _, ok, _ in checks)
    if a.synth:
        for kind in sorted({k for k, _ in by_kind}):
            print(f"  {kind}: {by_kind[(kind, True)]}/{by_kind[(kind, True)] + by_kind[(kind, False)]}")
    print(f"{n_ok}/{len(checks)} checks passed in {secs:.1f} s -> {out}")
    sys.exit(0 if n_ok == len(checks) else 1)


if __name__ == "__main__":
    main()
