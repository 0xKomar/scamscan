"""Rounds and the stratified draw: pool pairs -> gold entries (with the pair text frozen).

  .venv/bin/python -I eval/gold/sample.py draw [--dev 300 --validation 150 --test 200] [--max-per-item 3]
  .venv/bin/python -I eval/gold/sample.py show [--round dev]

Rounds are assigned by a hash of the pair id, so a pair always lands in the same round:
  test        hash shard [0, 0.25): a plain random draw (order by a second hash), held out, scored once at the end;
  validation  hash shard [0.25, 0.45): stratified, used only to choose among finalists;
  dev         hash shard [0.45, 1): stratified, for tuning and reading errors.
Stratified = round-robin over strata in strata.DRAW_ORDER, each stratum taking its next pair by hash order,
so every prefix of the draw is balanced: the pilot is the first k entries of dev (draw_rank < k).
A material appears at most --max-per-item times per round (diversity). Re-running `draw` keeps existing
entries and their labels; it only adds pairs missing from a round.
"""

from __future__ import annotations

import argparse
import collections
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from strata import DRAW_ORDER, primary_stratum  # noqa: E402

from gold import POOL_PATH, GoldEntry, PoolPair, Round, load_entries, read_jsonl, save_entries, unit_hash  # noqa: E402

SHARDS = {Round.test: (0.0, 0.25), Round.validation: (0.25, 0.45), Round.dev: (0.45, 1.0)}


def round_of(pid: str) -> Round:
    u = unit_hash(pid, "round:")
    return next(r for r, (lo, hi) in SHARDS.items() if lo <= u < hi)


def stratified_order(pairs: list[PoolPair], salt: str) -> list[tuple[PoolPair, str]]:
    by = collections.defaultdict(list)
    for p in pairs:
        by[primary_stratum(p.strata)].append(p)
    for s in by:
        by[s].sort(key=lambda p: unit_hash(p.pair_id, salt))
    out, pos = [], collections.Counter()
    order = [s.value for s in DRAW_ORDER if s.value in by]
    while True:
        moved = False
        for s in order:
            if pos[s] < len(by[s]):
                out.append((by[s][pos[s]], s))
                pos[s] += 1
                moved = True
        if not moved:
            return out


def draw(sizes: dict, max_per_item: int) -> list[GoldEntry]:
    from labelling import has_content, render_pair
    from pool import Materials

    pool = read_jsonl(POOL_PATH, PoolPair)
    existing = load_entries()
    have = {e.pair_id for e in existing}
    mats = None
    out = list(existing)
    for rnd, n in sizes.items():
        shard = [p for p in pool if round_of(p.pair_id) == rnd]
        if rnd == Round.test:
            ordered = [
                (p, primary_stratum(p.strata)) for p in sorted(shard, key=lambda p: unit_hash(p.pair_id, "test:"))
            ]
        else:
            ordered = stratified_order(shard, f"{rnd.value}:")
        mine = [e for e in existing if e.round == rnd]
        uses = collections.Counter(x for e in mine for x in (e.a, e.b))
        rank = max((e.draw_rank for e in mine), default=-1)
        count = len(mine)
        for p, s in ordered:
            if count >= n:
                break
            if p.pair_id in have or uses[p.a] >= max_per_item or uses[p.b] >= max_per_item:
                continue
            if mats is None:
                mats = Materials()
            ra, rb = mats.record(p.a), mats.record(p.b)
            if not (has_content(ra) and has_content(rb)):
                continue
            rank += 1
            count += 1
            uses.update((p.a, p.b))
            have.add(p.pair_id)
            out.append(
                GoldEntry(
                    pair_id=p.pair_id,
                    a=p.a,
                    b=p.b,
                    sources=p.sources,
                    stratum=s,
                    strata=p.strata,
                    round=rnd,
                    draw_rank=rank,
                    rendered=render_pair(ra, rb, p.sources, ("A", "B")),
                    rendered_b=render_pair(rb, ra, (p.sources[1], p.sources[0]), ("1", "2")),
                )
            )
    return out


def show(entries: list[GoldEntry], rnd: str | None) -> None:
    rows = [e for e in entries if rnd is None or e.round == rnd]
    by = collections.Counter((e.round.value, e.stratum) for e in rows)
    for (r, s), n in sorted(by.items()):
        print(f"{r:11s} {s:26s} {n}")
    print("organizer pairs:", sum(e.has_organizer for e in rows), "of", len(rows))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draw")
    d.add_argument("--dev", type=int, default=300)
    d.add_argument("--validation", type=int, default=150)
    d.add_argument("--test", type=int, default=200)
    d.add_argument("--max-per-item", type=int, default=3)
    s = sub.add_parser("show")
    s.add_argument("--round")
    args = ap.parse_args()
    if args.cmd == "draw":
        sizes = {Round.dev: args.dev, Round.validation: args.validation, Round.test: args.test}
        entries = draw({r: n for r, n in sizes.items() if n > 0}, args.max_per_item)
        save_entries(entries)
        show(entries, None)
    else:
        show(load_entries(), args.round)


if __name__ == "__main__":
    main()
