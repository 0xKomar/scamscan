"""Assess a folder of new materials against an analysed base (the jury's hidden-test-set entry point).

  python -I -m ftf.assess --base BASE --new NEW --out OUT [--level campaign|page|operator|tooling|all]
                          [--no-video] [--rdap FILE] [--rdap-offline] [--jobs N]
  python -I -m ftf.assess --base-features DIR --new-features DIR --out OUT     # records already extracted

BASE is a folder of raw materials (extracted here) or a features directory (one JSON record per
material, as ftf.extract writes). NEW is a folder of new materials in the organizer's layout: every
top-level folder is one material (a folder holding several page captures yields several items, as in
the sample). Steps:

  1. extract BASE (if raw) into OUT/base_features and NEW into OUT/new_features;
  2. build the base campaigns (OUT/base/graph.json, report.md, campaign ids C001...);
  3. assign every new item against the published base campaigns: attach / ambiguous / new. Each item
     is decided in a corpus of the base + that item only (as `ftf.run assign` and eval/stress.py do),
     so the rarity of base values does not shift when many new items arrive at once;
  4. group the new items among themselves in a corpus of base + all new items (used only for this),
     so several new items of one unseen campaign come back as one proposed group (NEW-01, ...);
  5. write OUT/results.csv, OUT/results.jsonl and OUT/summary.md.

One failing item never stops the rest: an empty, unreadable or unextractable material is reported as
`new` with an error note. The materials are only read; nothing is sent over the network unless
--rdap-live is given (domain names only).
"""

from __future__ import annotations

import argparse
import collections
import copy
import csv
import hashlib
import json
import os
import re
import sys
import time

from ftf.graph import LEVELS, Graph, assign, build_graph, confidence_label, score_group

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG = os.path.join(HERE, "config", "relations.toml")
NEW_PREFIX = "new__"
DECISION_PL = {"attach": "dołącz", "ambiguous": "niejednoznaczne", "new": "nowa kampania"}
CSV_FIELDS = [
    "item",
    "level",
    "decision",
    "campaign_id",
    "score",
    "runner_up",
    "runner_up_campaign",
    "proposed_group",
    "proposed_group_members",
    "duplicate_of",
    "evidence_1",
    "evidence_2",
    "evidence_3",
    "explanation",
    "errors",
]


# ---------------------------------------------------------------- input


def is_features_dir(path: str) -> bool:
    """A features directory holds top-level JSON records with an id and features."""
    for name in sorted(os.listdir(path)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(path, name), encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and "id" in rec and "features" in rec:
            return True
    return False


def extract_folder(data: str, out: str, video: bool, jobs: int) -> tuple[list[dict], str | None]:
    """Run ftf.extract on `data`; returns (records, error of the whole extraction or None)."""
    from ftf import extract

    data_abs, out_abs = os.path.realpath(data), os.path.realpath(out)
    if out_abs == data_abs or out_abs.startswith(data_abs + os.sep):
        raise SystemExit(f"--out must not be inside {data} (materials are read only)")
    os.makedirs(out, exist_ok=True)
    try:
        return extract.run(extract.Context(data, out, video), jobs), None
    except Exception as exc:  # noqa: BLE001  reported per material instead of stopping
        return [], f"extraction failed: {type(exc).__name__}: {str(exc)[:200]}"


def read_records(features_dir: str) -> tuple[list[dict], list[tuple[str, str]]]:
    """Valid records and (file name, error) for every record that cannot be used."""
    from ftf.models.records import FeatureRecord

    good, bad = [], []
    for name in sorted(os.listdir(features_dir)):
        path = os.path.join(features_dir, name)
        if not name.endswith(".json") or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, dict) or "features" not in raw:
                if isinstance(raw, dict) and "id" not in raw:
                    continue  # not a feature record (e.g. a manifest)
                raise ValueError("record has no features")
            FeatureRecord.model_validate(raw)
            good.append(raw)
        except Exception as exc:  # noqa: BLE001  one bad record must not stop the rest
            bad.append((name[: -len(".json")], f"unreadable record: {type(exc).__name__}: {str(exc)[:160]}"))
    return good, bad


def top_level_entries(root: str) -> list[str]:
    """Top-level material folders (each one is at least one material in the organizer layout)."""
    from ftf.extractor.items import JUNK

    return sorted(
        n
        for n in os.listdir(root)
        if n not in JUNK and not n.startswith((".", "_")) and os.path.isdir(os.path.join(root, n))
    )


def fingerprint(rec: dict) -> str | None:
    feats = {t: sorted(v) for t, v in (rec.get("features") or {}).items() if v}
    if not feats:
        return None
    return hashlib.sha256(json.dumps(feats, sort_keys=True).encode()).hexdigest()


def prefixed_sources(rec: dict, prefix: str | None) -> dict:
    """Point a record's source paths into the combined data root (OUT/_roots/<prefix>/...)."""
    src = rec.get("sources")
    if not isinstance(src, dict):
        return rec
    if prefix is None:
        return rec
    return dict(rec, sources={k: [f"{prefix}/{p}" for p in (v or [])] for k, v in src.items()})


def enriched_items(features_dir: str, cfg, rdap, data, rdap_live: bool, rdap_offline: bool) -> list:
    """Items of `features_dir` with every per-item enrichment of ftf.run.make_corpus applied.

    make_corpus = these steps + merge_visual_hashes + Corpus; the last two depend on the whole corpus,
    so `corpus_of` runs them per assessed corpus. tests/test_assess.py checks the two stay equal.
    """
    from ftf import generic
    from ftf.enrich import ct as ct_enrich
    from ftf.enrich import rdap as rdap_enrich
    from ftf.graph import enrich_generic, load_items

    items = load_items(features_dir)
    rdap_enrich.enrich(items, rdap, live=rdap_live or rdap_offline, offline=rdap_offline)
    enrich_generic(items, data)
    generic.add_domain_stems(items)
    ct_enrich.enrich(items, live=False, offline=False)
    return items


def corpus_of(items: list, cfg):
    """A corpus over copies of `items` (merging near-identical images across exactly these items)."""
    from ftf.graph import Corpus, merge_visual_hashes

    items = copy.deepcopy(items)
    merge_visual_hashes(items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12))
    return Corpus(items, cfg)


# ---------------------------------------------------------------- core


def assess(
    out: str,
    base: str | None = None,
    base_features: str | None = None,
    base_data: str | None = None,
    new: str | None = None,
    new_features: str | None = None,
    new_data: str | None = None,
    levels: tuple[str, ...] = ("campaign",),
    video: bool = True,
    config: str = DEFAULT_CONFIG,
    rdap: str | None = None,
    rdap_live: bool = False,
    rdap_offline: bool = False,
    jobs: int = 4,
) -> dict:
    from ftf.explain import Explainer
    from ftf.results import build_outputs, dataset_rows, write_dataset
    from ftf.run import make_corpus

    t0 = time.time()
    os.makedirs(out, exist_ok=True)
    timing: dict[str, float] = {}

    # 1. base and new feature records
    if base and not base_features:
        if is_features_dir(base):
            base_features = base
        else:
            base_data = base_data or base
            base_features = os.path.join(out, "base_features")
            _, err = extract_folder(base, base_features, video, jobs)
            if err:
                raise SystemExit(f"base: {err}")
    if not base_features:
        raise SystemExit("give --base or --base-features")
    timing["extract_base"] = round(time.time() - t0, 1)

    t1 = time.time()
    failures: dict[str, list[str]] = collections.defaultdict(list)  # new item -> errors (no usable record)
    if new and not new_features:
        if is_features_dir(new):
            new_features = new
        else:
            new_data = new_data or new
            new_features = os.path.join(out, "new_features")
            _, err = extract_folder(new, new_features, video, jobs)
            if err:
                for name in top_level_entries(new):
                    failures[name].append(err)
    if not new_features:
        raise SystemExit("give --new or --new-features")
    new_recs, bad = read_records(new_features) if os.path.isdir(new_features) else ([], [])
    for name, err in bad:
        failures[name.replace("__", "/")].append(err)
    if new_data and os.path.isdir(new_data):
        seen_parents = {r.get("parent") or r["id"].split("/")[0] for r in new_recs} | {
            r["id"].split("/")[0] for r in new_recs
        }
        for name in top_level_entries(new_data):
            if name not in seen_parents and not any(k.split("/")[0] == name for k in failures):
                failures[name].append("no usable files found (empty or unsupported material)")
    timing["extract_new"] = round(time.time() - t1, 1)

    base_recs, base_bad = read_records(base_features)
    if not base_recs:
        raise SystemExit(f"no usable base records in {base_features}")

    # combined data root so kit-agnostic features (DOM skeleton, tracking ids, request shape) see raw files
    roots = os.path.join(out, "_roots")
    os.makedirs(roots, exist_ok=True)
    have_data = False
    for name, src in (("b", base_data), ("n", new_data)):
        link = os.path.join(roots, name)
        if os.path.lexists(link):
            os.remove(link)
        if src and os.path.isdir(src):
            os.symlink(os.path.abspath(src), link)
            have_data = True

    merged = os.path.join(out, "_merged")
    os.makedirs(merged, exist_ok=True)
    for f in os.listdir(merged):
        os.remove(os.path.join(merged, f))
    from ftf.extract import record_filename

    def write(rec: dict) -> None:
        with open(os.path.join(merged, record_filename(rec["id"])), "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False)

    base_only = os.path.join(out, "_base")
    os.makedirs(base_only, exist_ok=True)
    for f in os.listdir(base_only):
        os.remove(os.path.join(base_only, f))
    for rec in base_recs:
        r = prefixed_sources(rec, "b" if base_data else None)
        write(r)
        with open(os.path.join(base_only, record_filename(r["id"])), "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False)
    new_only = os.path.join(out, "_new")
    os.makedirs(new_only, exist_ok=True)
    for f in os.listdir(new_only):
        os.remove(os.path.join(new_only, f))
    new_map: dict[str, dict] = {}  # merged id -> original record
    for rec in new_recs:
        uid = NEW_PREFIX + rec["id"]
        new_map[uid] = rec
        r = prefixed_sources(
            dict(rec, id=uid, parent=NEW_PREFIX + (rec.get("parent") or rec["id"])), "n" if new_data else None
        )
        write(r)
        with open(os.path.join(new_only, record_filename(uid)), "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False)
    data_root = roots if have_data else None

    # 2. base campaigns
    t2 = time.time()
    base_corpus = make_corpus(base_only, config, rdap, data_root, rdap_live, rdap_offline)
    export, lines, _, _ = build_outputs(base_corpus, {})
    export.pop("explanations", None)
    os.makedirs(os.path.join(out, "base"), exist_ok=True)
    with open(os.path.join(out, "base", "graph.json"), "w", encoding="utf-8") as fh:
        json.dump(export, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "base", "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    write_dataset(dataset_rows(base_corpus, export), os.path.join(out, "base"))
    timing["build_base"] = round(time.time() - t2, 1)

    # 3. decide every new item against base + THAT item only (as `ftf.run assign` and eval/stress.py do),
    #    so the rarity of base values does not shift with the size of the new set
    t3 = time.time()
    cfg = base_corpus.cfg
    base_items = enriched_items(base_only, cfg, rdap, data_root, rdap_live, rdap_offline)
    new_items = {it.id: it for it in enriched_items(new_only, cfg, rdap, data_root, rdap_live, rdap_offline)}
    new_ids = [i for i in new_map if i in new_items]
    # 4. the batch corpus (base + all new) is used only to propose groups among the new items
    corpus = make_corpus(merged, config, rdap, data_root, rdap_live, rdap_offline)
    base_fp = {fingerprint(r): r["id"] for r in base_recs}
    new_fp: dict[str, str] = {}
    duplicate_of: dict[str, str] = {}
    for uid in new_ids:
        fp = fingerprint(new_map[uid])
        if fp and fp in base_fp:
            duplicate_of[uid] = base_fp[fp]
        elif fp and fp in new_fp:
            duplicate_of[uid] = new_fp[fp]
        elif fp:
            new_fp[fp] = new_map[uid]["id"]

    rows: list[dict] = []
    proposals: dict[str, list[dict]] = {}
    decided_by_level: dict[str, dict[str, dict]] = {level: {} for level in levels}
    for uid in new_ids:
        corpus_error = ""
        try:
            one = corpus_of([*base_items, new_items[uid]], cfg)
            explainer = Explainer(one, None)
        except Exception as exc:  # noqa: BLE001  this item only
            one, explainer, corpus_error = None, None, f"corpus: {type(exc).__name__}: {exc}"
        for level in levels:
            stored = export["levels"][level]
            groups = [g["members"] for g in stored["groups"]] + [[m] for m in stored["singletons"]]
            ids = {tuple(g["members"]): g["id"] for g in stored["groups"]}
            rec = new_map[uid]
            errs = list(rec.get("errors") or [])
            if not rec.get("features"):
                errs.append("empty record: no features extracted")
            row = dict(item=rec["id"], level=level, errors="; ".join(errs))
            try:
                if one is None:
                    raise RuntimeError(corpus_error)
                published = Graph(level, one, [], [g for g in groups if all(m in one.items for m in g)])
                a = assign(uid, published)
                expl = explainer.assignment(a, published.groups, ids)
                gid = ids.get(tuple(a.group)) if a.group else None
                if a.group and not gid:
                    gid = f"solo:{a.group[0]}"
                top = a.candidates[0] if a.candidates else None
                ev = []
                for h in (top["evidence"] if top else [])[:3]:
                    vals = ", ".join(str(v)[:80] for v in h.values[:3]) or h.detail
                    ev.append(f"{h.family} ({explainer.fam_label(h.family)}) +{h.contribution}: {vals}")
                row.update(
                    decision=a.decision,
                    campaign_id=gid if a.decision != "new" else None,
                    nearest_campaign=gid,
                    score=a.score,
                    runner_up=a.runner_up,
                    runner_up_campaign=expl.get("runner_up_group"),
                    evidence=ev,
                    explanation=expl["sentence"],
                )
            except Exception as exc:  # noqa: BLE001  this item only
                row.update(
                    decision="new",
                    campaign_id=None,
                    score=0.0,
                    runner_up=0.0,
                    evidence=[],
                    explanation="Nowa grupa: nie udało się ocenić materiału (błąd przetwarzania).",
                )
                row["errors"] = "; ".join(x for x in (row["errors"], f"assign: {type(exc).__name__}: {exc}") if x)
            if uid in duplicate_of:
                row["duplicate_of"] = duplicate_of[uid]
            decided_by_level[level][uid] = row
    timing["decide"] = round(time.time() - t3, 1)

    for level in levels:
        decided = decided_by_level[level]
        rows.extend(decided.values())
        # new items among themselves: the engine's own graph over the new items only
        proposals[level] = []
        batch_ids = [i for i in new_ids if i in corpus.items]
        if len(batch_ids) > 1:
            g = build_graph(corpus, level, batch_ids)
            k = 0
            for members in g.groups:
                if len(members) < 2:
                    continue
                k += 1
                pid = f"NEW-{k:02d}"
                score, fams = score_group(members, g.edges)
                known = sorted({decided[m]["campaign_id"] for m in members if decided[m].get("campaign_id")})
                # (decisions above come from the one-item corpora; this graph only says which new items belong together)
                orig = [new_map[m]["id"] for m in members]
                proposals[level].append(
                    dict(
                        id=pid,
                        members=orig,
                        score=score,
                        confidence=confidence_label(score),
                        families=fams,
                        decision="joins_known" if known else "new_campaign",
                        known_campaigns=known,
                    )
                )
                for m in members:
                    decided[m]["proposed_group"] = pid
                    decided[m]["proposed_group_members"] = [x for x in orig if x != new_map[m]["id"]]
                    if decided[m]["decision"] == "new" and not known:
                        others = ", ".join(x for x in orig if x != new_map[m]["id"])
                        decided[m]["explanation"] += (
                            f" Razem z {others} tworzy proponowaną nową kampanię {pid}"
                            f" (pewność {score}, rodziny: {', '.join(fams)})."
                        )
        # materials that never became a record
        for name, errs in sorted(failures.items()):
            rows.append(
                dict(
                    item=name,
                    level=level,
                    decision="new",
                    campaign_id=None,
                    score=0.0,
                    runner_up=0.0,
                    evidence=[],
                    explanation="Nowa grupa: materiału nie dało się odczytać, więc nie ma dowodów powiązania.",
                    errors="; ".join(errs),
                )
            )
        rows.extend(
            dict(
                item=new_map[uid]["id"],
                level=level,
                decision="new",
                score=0.0,
                runner_up=0.0,
                evidence=[],
                explanation="Nowa grupa: rekord nie wszedł do korpusu.",
                errors="record not loaded",
            )
            for uid in new_map
            if uid not in new_items
        )
    timing["assign_and_group"] = round(time.time() - t3, 1)
    timing["total"] = round(time.time() - t0, 1)

    write_outputs(out, rows, proposals, export, levels, timing, base_bad, len(base_recs))
    return dict(rows=rows, proposals=proposals, base=export, timing=timing)


# ---------------------------------------------------------------- output


def write_outputs(out, rows, proposals, export, levels, timing, base_bad, n_base) -> None:
    with open(os.path.join(out, "results.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(out, "results.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            ev = r.get("evidence") or []
            flat = dict(r)
            flat["proposed_group_members"] = " ".join(r.get("proposed_group_members") or [])
            for k in range(3):
                flat[f"evidence_{k + 1}"] = ev[k] if k < len(ev) else ""
            w.writerow(flat)
    with open(os.path.join(out, "proposals.json"), "w", encoding="utf-8") as fh:
        json.dump(proposals, fh, ensure_ascii=False, indent=1)

    L = ["# Ocena nowych materiałów", ""]
    n_items = len({r["item"] for r in rows})
    L.append(f"Materiały w bazie: {n_base}. Nowe materiały: {n_items}. Czas: {timing['total']} s ({timing}).")
    if base_bad:
        L.append(f"Pominięte nieczytelne rekordy bazy: {', '.join(n for n, _ in base_bad)}.")
    L.append("")
    for level in levels:
        lr = [r for r in rows if r["level"] == level]
        c = collections.Counter(r["decision"] for r in lr)
        L += [
            f"## Poziom: {level}",
            "",
            "| decyzja | liczba |",
            "|---|---|",
            *(f"| {d} ({DECISION_PL[d]}) | {c.get(d, 0)} |" for d in ("attach", "ambiguous", "new")),
            f"| z błędem odczytu | {sum(1 for r in lr if r.get('errors'))} |",
            f"| duplikaty | {sum(1 for r in lr if r.get('duplicate_of'))} |",
            "",
            "### Kampanie bazowe i nowe materiały",
            "",
            "| kampania | członkowie w bazie | dołączone nowe | niejednoznaczne (najbliżej) |",
            "|---|---|---|---|",
        ]
        for g in export["levels"][level]["groups"]:
            att = [r["item"] for r in lr if r["decision"] == "attach" and r.get("campaign_id") == g["id"]]
            amb = [r["item"] for r in lr if r["decision"] == "ambiguous" and r.get("campaign_id") == g["id"]]
            L.append(f"| {g['id']} | {', '.join(g['members'])} | {', '.join(att) or '–'} | {', '.join(amb) or '–'} |")
        singles = export["levels"][level]["singletons"]
        for s in singles:
            att = [r["item"] for r in lr if r["decision"] != "new" and r.get("campaign_id") == f"solo:{s}"]
            if att:
                L.append(f"| solo:{s} (materiał bez grupy) | {s} | {', '.join(att)} | – |")
        if singles:
            L.append(f"\nMateriały bazy bez grupy: {', '.join(singles)}.")
        L += ["", "### Proponowane nowe grupy (nowe materiały powiązane ze sobą)", ""]
        props = proposals.get(level) or []
        if not props:
            L.append("Brak.")
        for p in props:
            what = (
                "nowa kampania"
                if p["decision"] == "new_campaign"
                else f"łączy się ze znanymi: {', '.join(p['known_campaigns'])}"
            )
            L.append(
                f"- **{p['id']}** ({what}): {', '.join(p['members'])}; pewność {p['score']} ({p['confidence']}), "
                f"rodziny: {', '.join(p['families'])}"
            )
        L += [
            "",
            "### Materiały ocenione jako nowe",
            "",
            "| materiał | grupa proponowana | uzasadnienie | błędy |",
            "|---|---|---|---|",
        ]
        for r in lr:
            if r["decision"] == "new":
                L.append(
                    f"| {r['item']} | {r.get('proposed_group') or '–'} | {_cell(r.get('explanation'))} | "
                    f"{_cell(r.get('errors')) or '–'} |"
                )
        L += [
            "",
            "### Wszystkie decyzje",
            "",
            "| materiał | decyzja | kampania | wynik | drugi | duplikat |",
            "|---|---|---|---|---|---|",
        ]
        for r in lr:
            L.append(
                f"| {r['item']} | {r['decision']} | {r.get('campaign_id') or '–'} | {r.get('score', 0)} | "
                f"{r.get('runner_up', 0)} | {r.get('duplicate_of') or '–'} |"
            )
        L.append("")
    with open(os.path.join(out, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


def _cell(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("|", "/"))[:400]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="ftf.assess", description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", help="analysed materials: raw folder or features directory")
    ap.add_argument("--base-features", help="features directory of the base (instead of --base)")
    ap.add_argument("--base-data", help="raw root the base records point to (optional, for kit-agnostic features)")
    ap.add_argument("--new", help="folder of new materials (raw, organizer layout) or a features directory")
    ap.add_argument("--new-features", help="features directory of the new materials (instead of --new)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--level", default="campaign", choices=[*LEVELS, "all"])
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--rdap", help="saved RDAP summary")
    ap.add_argument("--rdap-live", action="store_true", help="look up missing domains over RDAP (domain names only)")
    ap.add_argument("--rdap-offline", action="store_true", help="registration data from the RDAP cache only")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    if not (a.base or a.base_features) or not (a.new or a.new_features):
        ap.error("give --base (or --base-features) and --new (or --new-features)")
    for p in (a.base, a.base_features, a.new, a.new_features):
        if p and not os.path.isdir(p):
            ap.error(f"not a directory: {p}")
    levels = tuple(LEVELS) if a.level == "all" else (a.level,)
    res = assess(
        a.out,
        base=a.base,
        base_features=a.base_features,
        base_data=a.base_data,
        new=a.new,
        new_features=a.new_features,
        levels=levels,
        video=not a.no_video,
        config=a.config,
        rdap=a.rdap,
        rdap_live=a.rdap_live,
        rdap_offline=a.rdap_offline,
        jobs=a.jobs,
    )
    for level in levels:
        c = collections.Counter(r["decision"] for r in res["rows"] if r["level"] == level)
        print(
            f"[{level}] attach {c['attach']}, ambiguous {c['ambiguous']}, new {c['new']}; "
            f"proposed groups {len(res['proposals'][level])}"
        )
    print(f"{res['timing']['total']} s -> {a.out}/results.csv, results.jsonl, summary.md")


if __name__ == "__main__":
    main(sys.argv[1:])
