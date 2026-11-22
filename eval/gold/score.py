"""Score methods against the gold pairs: precision first.

  .venv/bin/python -I eval/gold/score.py [--round dev] [--first 40] [--out data/gold/score_dev.md]
        [--methods ours,baselines] [--no-baselines]

Gold label per pair = gold.final_label (human label, else a confident A/B agreement outside review);
unresolved and `unclear` pairs are excluded from every metric. Two truths are scored:
  campaign  positive = same_campaign; negative = same_operator_or_tooling or different
  operator  positive = same_campaign or same_operator_or_tooling; negative = different

Methods (a pair is predicted "linked" when):
  ours_{default,full}@{campaign,operator}:edge   the engine's direct edge at that level is linked
  ours_{default,full}@{campaign,operator}:group  both materials end in the same group (after the chaining guard)
  ours_{default,full}@campaign:weight            campaign weight before the threshold >= t (threshold method)
  baselines of eval/benchmark.py (imported, not reimplemented): naive_domain, naive_page, naive_title,
      visual, text_agglo, text_dbscan, structure, union, drew_moore; same cluster over all materials.
Threshold / tuned methods: the setting is chosen on one half of the gold pairs (hash of the pair id) by
F0.5 (precision-weighted) and reported on the other half, and vice versa; predictions are pooled.

Metrics: precision, recall, F1 with 95% intervals (Wilson for P and R; bootstrap for F1), overall and per
stratum; labeller A/B agreement (Cohen's kappa, 4 classes and binary same_campaign) and the human override
rate. Strata are sampling devices: the dev and validation rounds are stratified, so their overall numbers
are not pool-representative; the test round (plain random) is.
"""

from __future__ import annotations

import argparse
import collections
import math
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

from gold import GOLD_DIR, Label, final_label, load_entries, unit_hash  # noqa: E402

TRUTHS = {"campaign": {Label.same_campaign}, "operator": {Label.same_campaign, Label.same_operator_or_tooling}}
WEIGHT_GRID = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.2, 1.5, 2.0]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- statistics


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def prf(pred: list[bool], gold: list[bool]) -> dict:
    tp = sum(p and g for p, g in zip(pred, gold, strict=True))
    fp = sum(p and not g for p, g in zip(pred, gold, strict=True))
    fn = sum(g and not p for p, g in zip(pred, gold, strict=True))
    P = tp / (tp + fp) if tp + fp else None
    R = tp / (tp + fn) if tp + fn else None
    F = 2 * P * R / (P + R) if P and R else (0.0 if P is not None and R is not None else None)
    return dict(
        n=len(gold), pos=tp + fn, tp=tp, fp=fp, fn=fn, P=P, R=R, F=F, P_ci=wilson(tp, tp + fp), R_ci=wilson(tp, tp + fn)
    )


def f1_ci(pred, gold, reps=1000, seed=0):
    if not gold:
        return None
    rng = random.Random(seed)
    n, vals = len(gold), []
    for _ in range(reps):
        idx = [rng.randrange(n) for _ in range(n)]
        f = prf([pred[i] for i in idx], [gold[i] for i in idx])["F"]
        if f is not None:
            vals.append(f)
    if not vals:
        return None
    vals.sort()
    return vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals)) - 1]


def fbeta(pred, gold, beta=0.5):
    m = prf(pred, gold)
    P, R = m["P"] or 0.0, m["R"] or 0.0
    return (1 + beta**2) * P * R / (beta**2 * P + R) if P + R else 0.0


def kappa(x: list[str], y: list[str]) -> float | None:
    n = len(x)
    if n == 0:
        return None
    po = sum(a == b for a, b in zip(x, y, strict=True)) / n
    cx, cy = collections.Counter(x), collections.Counter(y)
    pe = sum(cx[k] * cy[k] for k in set(cx) | set(cy)) / (n * n)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


# ---------------------------------------------------------------- method predictions


def engine_predictions(pairs, mats) -> dict:
    """method -> {settings key -> [bool per pair]}; single-setting methods use key ''."""
    from pool import EngineRun

    out = {}
    for key in ("default", "full"):
        run = EngineRun(mats, key)
        for level in ("campaign", "operator"):
            v = [run.verdict(a, b, level) for a, b in pairs]
            out[f"ours_{key}@{level}:edge"] = {"": [x["edge"] for x in v]}
            out[f"ours_{key}@{level}:group"] = {"": [x["group"] for x in v]}
            if level == "campaign":
                out[f"ours_{key}@{level}:weight"] = {f"t={t}": [x["raw"] >= t for x in v] for t in WEIGHT_GRID}
    return out


def baseline_predictions(pairs, mats) -> dict:
    from eval.benchmark import Mods, build_methods, fmt_params

    items = mats.items
    M = Mods(items)
    idx = {it.id: n for n, it in enumerate(items)}
    allidx = np.arange(len(items))
    qa = [idx[a] for a, _ in pairs]
    qb = [idx[b] for _, b in pairs]
    methods = build_methods()
    out, params = {}, {}
    for name, m in methods.items():
        if name == "union":
            continue
        t = time.time()
        grid = m.grid(M)
        labs = m.cluster_grid(M, allidx, grid)
        out[name] = {
            fmt_params(p) or "": list(map(bool, lab[qa] == lab[qb])) for p, lab in zip(grid, labs, strict=True)
        }
        params[name] = {fmt_params(p) or "": p for p in grid}
        log(f"  {name}: {len(grid)} settings, {time.time() - t:.0f}s")
    return out, params, methods, M, allidx, qa, qb


# ---------------------------------------------------------------- cross-fitting


def cross_fit(settings: dict, gold: list[bool], half: list[int]) -> tuple[list[bool], list[str]]:
    """Pick the setting by F0.5 on one half, predict the other half with it; both directions."""
    if len(settings) == 1:
        return next(iter(settings.values())), [next(iter(settings))] * 2
    pred, chosen = [False] * len(gold), []
    for h in (0, 1):
        tune = [i for i in range(len(gold)) if half[i] != h]
        best = max(
            settings,
            key=lambda k: (fbeta([settings[k][i] for i in tune], [gold[i] for i in tune]), list(settings).index(k)),
        )
        chosen.append(best)
        for i in range(len(gold)):
            if half[i] == h:
                pred[i] = settings[best][i]
    return pred, chosen


def union_predictions(base, params, methods, M, allidx, qa, qb, gold, half) -> tuple[list[bool], list[str]]:
    """union of eval/benchmark.py with each part's setting chosen on the tuning half."""
    u = methods["union"]
    pred, chosen = [False] * len(gold), []
    for h in (0, 1):
        tune = [i for i in range(len(gold)) if half[i] != h]
        p = {}
        for part in u.parts:
            st = base[part]
            best = max(st, key=lambda k: (fbeta([st[k][i] for i in tune], [gold[i] for i in tune]), list(st).index(k)))
            p[part] = params[part][best]
        lab = u.cluster_grid(M, allidx, [p])[0]
        same = lab[qa] == lab[qb]
        for i in range(len(gold)):
            if half[i] == h:
                pred[i] = bool(same[i])
        chosen.append("parts tuned")
    return pred, chosen


# ---------------------------------------------------------------- report


def fmt(x):
    return "-" if x is None else f"{x:.2f}"


def fci(ci):
    return "" if ci is None else f" [{ci[0]:.2f}, {ci[1]:.2f}]"


def table(rows: list[tuple[str, dict, tuple | None, str]]) -> list[str]:
    out = [
        "| method | n | pos | TP | FP | FN | precision [95%] | recall [95%] | F1 [95%] | setting |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, m, fc, setting in rows:
        out.append(
            f"| {name} | {m['n']} | {m['pos']} | {m['tp']} | {m['fp']} | {m['fn']} | "
            f"{fmt(m['P'])}{fci(m['P_ci'])} | {fmt(m['R'])}{fci(m['R_ci'])} | {fmt(m['F'])}{fci(fc)} | {setting} |"
        )
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--round", default="dev")
    ap.add_argument("--first", type=int, help="only entries with draw_rank < FIRST (the pilot)")
    ap.add_argument("--out")
    ap.add_argument("--no-baselines", action="store_true")
    args = ap.parse_args()
    from pool import Materials

    all_entries = [
        e for e in load_entries() if e.round == args.round and (args.first is None or e.draw_rank < args.first)
    ]
    labelled = [e for e in all_entries if final_label(e) not in (None, Label.unclear)]
    mats = Materials()
    labelled = [e for e in labelled if e.a in mats.byid and e.b in mats.byid]
    lines = [f"# Gold-set score: round `{args.round}`" + (f", first {args.first} (pilot)" if args.first else ""), ""]
    # agreement
    both = [e for e in all_entries if e.labeller_a and e.labeller_b]
    k4 = kappa([e.labeller_a.label.value for e in both], [e.labeller_b.label.value for e in both])
    k2 = kappa(
        [str(e.labeller_a.label == Label.same_campaign) for e in both],
        [str(e.labeller_b.label == Label.same_campaign) for e in both],
    )
    agree = sum(e.labeller_a.label == e.labeller_b.label for e in both)
    resolved = [e for e in both if e.human_label is not None]
    overridden = sum(e.human_label != e.labeller_a.label or e.human_label != e.labeller_b.label for e in resolved)
    status = collections.Counter(e.review_status.value for e in all_entries)
    finals = collections.Counter((final_label(e).value if final_label(e) else "unresolved") for e in all_entries)
    lines += [
        "## Labels",
        "",
        f"- entries: {len(all_entries)}; labelled by A and B: {len(both)}; review status: {dict(status)}",
        f"- final labels: {dict(finals)}; scored (resolved, not unclear): {len(labelled)}",
        f"- A/B raw agreement {agree}/{len(both)}; Cohen's kappa 4-class {fmt(k4)}, binary same_campaign {fmt(k2)}",
        "- **Caveat:** A and B are two runs of the same model family (Claude). Their agreement overstates real "
        "reliability; contested pairs and the 5% hash sample go to review (human or a Claude adjudicator, recorded in reviewed_by).",
        f"- human override rate: {overridden}/{len(resolved)}" + (" (no human decisions yet)" if not resolved else ""),
        "",
    ]
    if not labelled:
        lines.append("No scored pairs.")
        print("\n".join(lines))
        return
    pairs = [(e.a, e.b) for e in labelled]
    half = [int(unit_hash(e.pair_id, "half:") < 0.5) for e in labelled]
    preds = engine_predictions(pairs, mats)
    base = params = None
    if not args.no_baselines:
        base, params, methods, M, allidx, qa, qb = baseline_predictions(pairs, mats)
        preds.update(base)
    lines += [
        "Threshold and tuned methods: setting chosen on one half (pair-id hash) by F0.5, reported on the "
        "other; `setting` shows the choice for half 0 | half 1.",
        "",
    ]
    for truth, positive in TRUTHS.items():
        gold = [final_label(e) in positive for e in labelled]
        rows, final_preds = [], {}
        for name, settings in preds.items():
            pred, chosen = cross_fit(settings, gold, half)
            final_preds[name] = pred
            rows.append(
                (name, prf(pred, gold), f1_ci(pred, gold), " | ".join(dict.fromkeys(chosen)) if chosen[0] else "")
            )
        if base is not None:
            pred, chosen = union_predictions(base, params, methods, M, allidx, qa, qb, gold, half)
            final_preds["union"] = pred
            rows.append(("union", prf(pred, gold), f1_ci(pred, gold), "parts tuned per half"))
        rows.sort(key=lambda r: (-(r[1]["P"] or 0), -(r[1]["R"] or 0)))
        lines += [f"## Truth: {truth} level ({sum(gold)} positive of {len(gold)})", "", *table(rows), ""]
        # per stratum, for the engine's headline methods and the best baseline by precision
        heads = [
            n
            for n in (
                "ours_default@campaign:group",
                "ours_full@campaign:group",
                "ours_default@operator:group",
                "union",
                "naive_title",
                "visual",
            )
            if n in final_preds
        ]
        lines += [
            f"### Per stratum ({truth} truth)",
            "",
            "| stratum | n | pos | " + " | ".join(f"{h} P / R" for h in heads) + " |",
            "|---|---|---|" + "---|" * len(heads),
        ]
        by = collections.defaultdict(list)
        for i, e in enumerate(labelled):
            by[e.stratum].append(i)
        for s, ix in sorted(by.items()):
            g = [gold[i] for i in ix]
            cells = []
            for h in heads:
                m = prf([final_preds[h][i] for i in ix], g)
                cells.append(f"{fmt(m['P'])}{fci(m['P_ci'])} / {fmt(m['R'])}")
            lines.append(f"| {s} | {len(ix)} | {sum(g)} | " + " | ".join(cells) + " |")
        lines.append("")
    text = "\n".join(lines) + "\n"
    out = args.out or os.path.join(
        GOLD_DIR, f"score_{args.round}" + (f"_first{args.first}" if args.first else "") + ".md"
    )
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text)
    log(out)


if __name__ == "__main__":
    main()
