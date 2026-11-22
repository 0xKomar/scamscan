"""Human review of contested pairs.

  .venv/bin/python -I eval/gold/review.py build [--round dev] [--first 40] [--out data/gold/review/worksheet.md]
  .venv/bin/python -I eval/gold/review.py apply --decisions data/gold/review/decisions.json

A pair needs a human when A and B disagree, either is low-confidence, either says unclear, it involves
organizer materials, or it falls in the fixed 5% audit sample (hash of the pair id); see gold.review_reasons.
Only pairs labelled by both A and B are put on the worksheet.

`build` writes a numbered Markdown worksheet (pair text as the labellers saw it, both labels and notes, the
reasons for review) and a decisions template {pair_id: null}. Fill in one of same_campaign,
same_operator_or_tooling, different, unclear, or {"label": ..., "note": ...}. `apply` records human_label;
null stays unresolved. A pair is never resolved by defaulting to a labeller.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gold import GOLD_DIR, Label, ReviewStatus, load_entries, review_reasons, save_entries  # noqa: E402

REVIEW_DIR = os.path.join(GOLD_DIR, "review")


def build(rnd: str | None, first: int | None, out: str) -> int:
    entries = [
        e
        for e in load_entries()
        if (rnd is None or e.round == rnd)
        and (first is None or e.draw_rank < first)
        and e.labeller_a
        and e.labeller_b
        and e.review_status == ReviewStatus.pending
    ]
    lines = [
        "# Review worksheet",
        "",
        "For each pair, decide the label using eval/gold/RUBRIC.md and write it into the decisions file "
        f"(`{os.path.basename(out).replace('.md', '')}.decisions.json`) under the pair id. "
        "Leave null to keep it unresolved.",
        "",
        f"{len(entries)} pairs. Labels: same_campaign, same_operator_or_tooling, different, unclear.",
        "",
    ]
    template = {}
    for n, e in enumerate(entries, 1):
        a, b = e.labeller_a, e.labeller_b
        lines += [
            "---",
            "",
            f"## {n}. `{e.pair_id}`",
            "",
            f"Round {e.round.value}, stratum `{e.stratum}`, sources {e.sources[0]} / {e.sources[1]}. "
            f"Needs review: {'; '.join(review_reasons(e))}.",
            "",
            f"- **Labeller A**: `{a.label.value}` ({a.confidence.value}): {a.note}",
            f"- **Labeller B** (same model family, saw sides swapped): `{b.label.value}` "
            f"({b.confidence.value}): {b.note}",
            "",
            e.rendered,
            "",
        ]
        template[e.pair_id] = e.human_label.value if e.human_label else None
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    dec = out.replace(".md", ".decisions.json")
    if not os.path.exists(dec):
        with open(dec, "w", encoding="utf-8") as fh:
            json.dump(template, fh, indent=1, ensure_ascii=False)
    print(f"{out}\n{dec}\n{len(entries)} pairs to review")
    return len(entries)


def apply(path: str, by: str = "human") -> None:
    decisions = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = load_entries()
    byid = {e.pair_id: e for e in entries}
    done, unknown, skipped = 0, [], 0
    for pid, d in decisions.items():
        if pid not in byid:
            unknown.append(pid)
            continue
        if d is None or d == "":
            skipped += 1
            continue
        label, note = (d.get("label"), d.get("note", "")) if isinstance(d, dict) else (d, "")
        if label is None:
            skipped += 1
            continue
        byid[pid].human_label = Label(label)
        byid[pid].human_note = note or ""
        byid[pid].reviewed_by = by
        done += 1
    save_entries(entries)
    print(f"recorded {done} labels by {by}; {skipped} left unresolved; unknown ids: {unknown or 'none'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--round")
    b.add_argument("--first", type=int)
    b.add_argument("--out", default=os.path.join(REVIEW_DIR, "worksheet.md"))
    a = sub.add_parser("apply")
    a.add_argument("--decisions", required=True)
    a.add_argument("--by", default="human", choices=["human", "claude-adjudicator"])
    args = ap.parse_args()
    if args.cmd == "build":
        build(args.round, args.first, args.out)
    else:
        apply(args.decisions, args.by)


if __name__ == "__main__":
    main()
