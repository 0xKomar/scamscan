"""Command line: build the evidence graph, evaluate it, assign new items.

  python -m ftf.run build  --features DIR [--rdap FILE] [--out DIR] [--state FILE]
  python -m ftf.run eval   --features DIR [--rdap FILE] --truth FILE [--out DIR]
  python -m ftf.run assign --features DIR --item ID [--rdap FILE]
  add --rdap-live to look up domains missing from --rdap over RDAP (cached in data/rdap_cache.json),
  or --rdap-offline to use only that cache; --ct-live / --ct-offline likewise for crt.sh (data/ct_cache.json)

Run from the project root. Paths to organizer data are always arguments.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys

from ftf.graph import LEVELS, Config, Corpus, assign, build_graph, enrich_generic, load_items, merge_visual_hashes
from ftf.results import build_outputs

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_corpus(
    features: str,
    config: str,
    rdap: str | None = None,
    data: str | None = None,
    rdap_live: bool = False,
    rdap_offline: bool = False,
    ct_live: bool = False,
    ct_offline: bool = False,
) -> Corpus:
    """Load feature records, enrich them and index them for scoring.

    rdap: saved RDAP summary file; rdap_live: also look up missing domains (cache, then RDAP);
    rdap_offline: like rdap_live but from the cache only.
    ct_live / ct_offline: certificate features from crt.sh (cached) / from the cache only.
    """
    cfg = Config.load(config)
    items = load_items(features)
    enrich_items(items, rdap, data, rdap_live, rdap_offline, ct_live, ct_offline)
    pool = merge_visual_hashes(
        items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12)
    )
    corpus = Corpus(items, cfg)
    corpus.visual_pool = pool  # lets new material join the visual clusters without a rebuild (Corpus.extend)
    return corpus


def enrich_items(
    items: list,
    rdap: str | None = None,
    data: str | None = None,
    rdap_live: bool = False,
    rdap_offline: bool = False,
    ct_live: bool = False,
    ct_offline: bool = False,
) -> None:
    """Per-item enrichment (registration data, generic and narrative features, domain stems, certificates);
    the same for a corpus and for material added to it later."""
    from ftf import generic
    from ftf.enrich import ct as ct_enrich
    from ftf.enrich import rdap as rdap_enrich

    rdap_enrich.enrich(items, rdap, live=rdap_live or rdap_offline, offline=rdap_offline)
    enrich_generic(items, data)
    generic.add_domain_stems(items)
    ct_enrich.enrich(items, live=ct_live or ct_offline, offline=ct_offline)


def load_corpus(args) -> Corpus:
    return make_corpus(
        args.features,
        args.config,
        args.rdap,
        args.data,
        args.rdap_live,
        args.rdap_offline,
        getattr(args, "ct_live", False),
        getattr(args, "ct_offline", False),
    )


def cmd_build(args) -> None:
    corpus = load_corpus(args)
    os.makedirs(args.out, exist_ok=True)
    state = {}
    if args.state and os.path.exists(args.state):
        with open(args.state, encoding="utf-8") as fh:
            state = json.load(fh)
    export, lines, new_state, _ = build_outputs(corpus, state)
    explanations = export.pop("explanations")  # as in the pipeline: graph.json without explanations
    with open(os.path.join(args.out, "graph.json"), "w", encoding="utf-8") as fh:
        json.dump(export, fh, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(args.out, "explanations.json"), "w", encoding="utf-8") as fh:
        json.dump(explanations, fh, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    from ftf.results import dataset_rows, write_dataset

    write_dataset(dataset_rows(corpus, export), args.out)
    if args.state:
        os.makedirs(os.path.dirname(os.path.abspath(args.state)), exist_ok=True)
        with open(args.state, "w", encoding="utf-8") as fh:
            json.dump(new_state, fh, indent=1)
    print("\n".join(ln for ln in lines if ln.startswith(("## Level", "- **", "- not linked"))))
    print(f"\nwrote {args.out}/graph.json and report.md")


def cmd_eval(args) -> None:
    """Leave-one-out and leave-one-group-out against a truth file.

    truth file: {"level": {"variant name": {"item id": "group label", ...}}}
    """
    corpus = load_corpus(args)
    with open(args.truth, encoding="utf-8") as fh:
        truth_all = json.load(fh)
    ids = list(corpus.items)
    cache: dict = {}
    lines = [
        "# Evaluation",
        "",
        f"{corpus.n} items. Numbers on a corpus this small show consistency, not accuracy.",
        "",
    ]
    for level, variants in truth_all.items():
        for name, truth in variants.items():
            missing = [i for i in ids if i not in truth]
            if missing:
                lines.append(f"(truth '{name}' has no label for {missing}; those items are skipped)")
            rows = []
            # leave one out: remove the item, regroup the rest, assign it back
            for i in ids:
                if i not in truth:
                    continue
                rest = [j for j in ids if j != i]
                g = build_graph(corpus, level, rest, hit_cache=cache)
                a = assign(i, g, hit_cache=cache)
                should = {j for j in rest if truth.get(j) == truth[i]}
                if not should:
                    kind = "new-correct" if a.decision == "new" else "false-attach"
                elif a.decision == "new":
                    kind = "missed"
                else:
                    kind = (
                        "correct"
                        if set(a.group) & should and not (set(a.group) - should)
                        else "partly-correct"
                        if set(a.group) & should
                        else "wrong-group"
                    )
                rows.append((i, kind, a))
            # leave one group out: every member must come back as new
            lgo = []
            for label in sorted(set(truth.values())):
                members = [i for i in ids if truth.get(i) == label]
                rest = [j for j in ids if truth.get(j) != label]
                g = build_graph(corpus, level, rest, hit_cache=cache)
                for m in members:
                    a = assign(m, g, hit_cache=cache)
                    lgo.append((m, a.decision == "new", a))
            ok = sum(k in ("correct", "new-correct") for _, k, _ in rows)
            lines += [
                f"## {level} / {name}",
                "",
                f"- leave-one-out: {ok}/{len(rows)} correct; {dict(collections.Counter(k for _, k, _ in rows))}",
                f"- leave-one-group-out (unseen campaign must be flagged new): {sum(n for _, n, _ in lgo)}/{len(lgo)}",
            ]
            for i, k, a in rows:
                if k not in ("correct", "new-correct"):
                    ev = "; ".join(
                        f"{h.family} +{h.contribution}" for h in (a.candidates[0]["evidence"] if a.candidates else [])
                    )
                    lines.append(
                        f"  - {i}: {k}, {a.decision} {a.group} score {a.score} (runner-up {a.runner_up}) [{ev}]"
                    )
            for m, is_new, a in lgo:
                if not is_new:
                    ev = "; ".join(f"{h.family} +{h.contribution}" for h in a.candidates[0]["evidence"])
                    lines.append(f"  - unseen {m} attached to {a.group} score {a.score} [{ev}]")
            lines.append("")
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "eval.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def cmd_assign(args) -> None:
    corpus = load_corpus(args)
    rest = [i for i in corpus.items if i != args.item]
    for level in LEVELS:
        g = build_graph(corpus, level, rest)
        a = assign(args.item, g)
        print(f"[{level}] {a.decision}: {a.group} score {a.score} runner-up {a.runner_up}")
        for c in a.candidates[:3]:
            if c["score"] <= 0:
                continue
            print(
                f"   {c['group']} {c['score']} via "
                + "; ".join(f"{h.family} +{h.contribution} {h.values[:2] or h.detail}" for h in c["evidence"][:4])
            )


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="ftf")
    p.add_argument("command", choices=["build", "eval", "assign"])
    p.add_argument("--features", required=True)
    p.add_argument("--rdap")
    p.add_argument("--rdap-live", action="store_true", help="look up domains missing from --rdap over RDAP (cached)")
    p.add_argument("--rdap-offline", action="store_true", help="registration data from the RDAP cache only")
    p.add_argument(
        "--ct-live", action="store_true", help="certificate features from crt.sh (only domain names leave; cached)"
    )
    p.add_argument("--ct-offline", action="store_true", help="certificate features from the crt.sh cache only")
    p.add_argument("--data", help="root of the raw materials the feature records point to")
    p.add_argument("--config", default=os.path.join(HERE, "config", "relations.toml"))
    p.add_argument("--out", default=os.path.join(HERE, "out"))
    p.add_argument("--state")
    p.add_argument("--truth")
    p.add_argument("--item")
    args = p.parse_args(argv)
    {"build": cmd_build, "eval": cmd_eval, "assign": cmd_assign}[args.command](args)


if __name__ == "__main__":
    main(sys.argv[1:])
