"""The analysis pipeline as explicit stages, each leaving an artifact and counts.

  python -m ftf.pipeline --data ROOT [--rdap FILE] [--no-video] [--runs DIR]
  python -m ftf.pipeline --features DIR [--data ROOT]          # records already extracted

A run lives in runs/<run_id>/ and every stage writes into its own numbered folder,
so the data flow can be followed on disk and through the API:

  01_ingest/items.json       which items were found and which files each one has
  02_extract/features/       one feature record per item (+ coverage.md)
  03_enrich/corpus.json      per item: feature counts by relation family after enrichment,
                             values ignored as common, feature types not scored
  04_link/stats.json         per link level: pairs with evidence, links, conflicts, guard cuts
  05_group/graph.json        groups per level with members, confidence and every edge's evidence
  05_group/state.json        campaign registry (stable ids across runs)
  06_report/report.md        analyst's note in Polish
  06_report/explanations.json  Polish explanations per link, group and item (ftf/explain.py)

run.json records each stage's status, timing, inputs, output counts and artifacts.
It is rewritten after every stage, so a client can poll it while a run is in progress.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import shutil
import sys
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RUNS = os.path.join(HERE, "runs")
DEFAULT_CONFIG = os.path.join(HERE, "config", "relations.toml")
DEFAULT_STATE = os.path.join(HERE, "state", "campaigns.json")

STAGES = [
    ("ingest", "Find items in the input folder"),
    ("extract", "Extract a feature record per item"),
    ("enrich", "Enrich: domain registration, kit-agnostic features, shared-infrastructure filter, image matching"),
    ("link", "Compare items pairwise and weigh the evidence per link level"),
    ("group", "Group linked items and keep campaign ids stable"),
    ("report", "Explain groups, items and links (Polish)"),
]


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


@dataclass
class Stage:
    name: str
    title: str
    status: str = "pending"            # pending | running | done | skipped | failed
    started_at: str | None = None
    finished_at: str | None = None
    seconds: float | None = None
    inputs: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class Run:
    id: str
    dir: str
    created_at: str
    params: dict
    status: str = "pending"            # pending | running | done | failed
    stages: list[Stage] = field(default_factory=lambda: [Stage(n, t) for n, t in STAGES])

    def stage(self, name: str) -> Stage:
        return next(s for s in self.stages if s.name == name)

    def path(self, *parts: str) -> str:
        return os.path.join(self.dir, *parts)

    def save(self) -> None:
        tmp = self.path("run.json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(asdict(self) | {"dir": None}, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path("run.json"))


class StageFailed(Exception):
    pass


def _write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)


def _stage(run: Run, name: str):
    """Context manager: mark a stage running, then done or failed, and persist run.json."""
    class _Ctx:
        def __enter__(self_inner):
            st = run.stage(name)
            st.status, st.started_at = "running", now()
            self_inner.t0 = time.time()
            run.save()
            return st

        def __exit__(self_inner, exc_type, exc, tb):
            st = run.stage(name)
            st.finished_at, st.seconds = now(), round(time.time() - self_inner.t0, 2)
            if exc is None:
                st.status = "done" if st.status == "running" else st.status
            else:
                st.status = "failed"
                st.error = f"{exc_type.__name__}: {exc}"
                run.status = "failed"
                _write_json(run.path("error.json"), {"stage": name, "traceback": traceback.format_exc()})
            run.save()
            return False
    return _Ctx()


# ---------------------------------------------------------------- stages

def stage_ingest(run: Run, data: str | None, features_in: str | None) -> None:
    with _stage(run, "ingest") as st:
        if not data:
            st.status = "skipped"
            st.inputs = {"features": features_in}
            st.outputs = {"reason": "feature records given directly"}
            return
        from ftf.extractor.items import discover
        items = discover(data)
        rows = [dict(id=i.id, parent=i.parent, html=len(i.html), mhtml=len(i.mhtml), har=len(i.har),
                     media=len(i.media), info=len(i.info), manifest=bool(i.manifest), notes=i.notes)
                for i in items]
        _write_json(run.path("01_ingest", "items.json"), rows)
        kinds = collections.Counter()
        for r in rows:
            for k in ("html", "mhtml", "har", "media", "info"):
                kinds[k] += r[k]
        st.inputs = {"data": data}
        st.outputs = {"items": len(rows), "files_by_kind": dict(kinds),
                      "items_without_page": sum(1 for r in rows if not (r["html"] or r["mhtml"] or r["har"]))}
        st.artifacts = ["01_ingest/items.json"]


def stage_extract(run: Run, data: str | None, features_in: str | None, no_video: bool, jobs: int) -> str:
    out = run.path("02_extract", "features")
    with _stage(run, "extract") as st:
        if not data:
            st.status = "skipped"
            st.inputs = {"features": features_in}
            st.outputs = {"reason": "feature records given directly", "records": len(
                [f for f in os.listdir(features_in) if f.endswith(".json")])}
            return features_in
        from ftf import extract
        records = extract.run(extract.Context(data, out, not no_video), jobs)
        types = collections.Counter(t for r in records for t in r.get("features", {}))
        st.inputs = {"data": data, "video": not no_video}
        st.outputs = {"records": len(records),
                      "records_with_errors": sum(1 for r in records if r.get("errors")),
                      "feature_types": len(types),
                      "values": sum(len(v) for r in records for v in r.get("features", {}).values()),
                      "most_common_feature_types": dict(types.most_common(10))}
        st.artifacts = ["02_extract/features/", "02_extract/features/coverage.md"]
    return out


def stage_enrich(run: Run, features: str, data: str | None, rdap: str | None, config: str):
    from ftf.run import make_corpus
    with _stage(run, "enrich") as st:
        corpus = make_corpus(features, config, rdap, data)
        per_item = {}
        for it in corpus.items.values():
            fam = collections.Counter()
            for t, vals in it.features.items():
                fam[corpus.cfg.type_to_family.get(t, "(not scored)")] += len(vals)
            per_item[it.id] = dict(domain=it.domain, observed=it.observed.isoformat() if it.observed else None,
                                   registered=it.registered.isoformat() if it.registered else None,
                                   values_by_family=dict(fam.most_common()))
        common = {t: sorted(v for v, n in c.items() if corpus.is_common(t, v))[:20]
                  for t, c in corpus.df.items()}
        _write_json(run.path("03_enrich", "corpus.json"), dict(
            items=per_item, common_limit=corpus.common_limit,
            common_values={t: v for t, v in common.items() if v}, not_scored_types=corpus.unmapped))
        st.inputs = {"features": features, "rdap": rdap, "raw_data_for_generic_features": data, "config": config}
        st.outputs = {"items": corpus.n, "common_limit": corpus.common_limit,
                      "background_values": sum(len(v) for v in corpus.background.values()),
                      "items_with_registration_date": sum(1 for it in corpus.items.values() if it.registered),
                      "not_scored_types": len(corpus.unmapped)}
        st.artifacts = ["03_enrich/corpus.json"]
    return corpus


def stage_link_group_report(run: Run, corpus, state_path: str | None, data: str | None = None) -> dict:
    from ftf.results import build_outputs
    state = {}
    if state_path and os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
    with _stage(run, "link") as st:
        export, lines, new_state, stats = build_outputs(corpus, state, data)
        explanations = export.pop("explanations")
        _write_json(run.path("04_link", "stats.json"), stats)
        st.inputs = {"items": corpus.n, "levels": list(stats)}
        st.outputs = {lvl: {k: s[k] for k in ("pairs_with_evidence", "linked", "blocked_by_conflict", "cut_by_guard")}
                      for lvl, s in stats.items()}
        st.artifacts = ["04_link/stats.json"]
    with _stage(run, "group") as st:
        _write_json(run.path("05_group", "graph.json"), export)
        _write_json(run.path("05_group", "state.json"), new_state)
        if state_path:
            os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
            shutil.copyfile(run.path("05_group", "state.json"), state_path)
        st.inputs = {"previous_state": state_path if state else None}
        st.outputs = {lvl: {k: s[k] for k in ("groups", "items_in_groups", "singletons", "registry_events")}
                      for lvl, s in stats.items()}
        st.artifacts = ["05_group/graph.json", "05_group/state.json"]
    with _stage(run, "report") as st:
        os.makedirs(run.path("06_report"), exist_ok=True)
        with open(run.path("06_report", "report.md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        _write_json(run.path("06_report", "explanations.json"), explanations)
        st.outputs = {"lines": len(lines),
                      "explained": {lvl: {k: len(v[k]) for k in ("links", "groups", "items")}
                                    for lvl, v in explanations["levels"].items()}}
        st.artifacts = ["06_report/report.md", "06_report/explanations.json"]
    return export


# ---------------------------------------------------------------- run

def new_run(runs_dir: str, params: dict) -> Run:
    rid = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    run = Run(id=rid, dir=os.path.join(runs_dir, rid), created_at=now(), params=params)
    os.makedirs(run.dir, exist_ok=True)
    run.save()
    return run


def execute(run: Run) -> Run:
    """Run every stage of an already created run. Exceptions mark the run failed and stop it."""
    p = run.params
    run.status = "running"
    run.save()
    try:
        stage_ingest(run, p.get("data"), p.get("features"))
        features = stage_extract(run, p.get("data"), p.get("features"), p.get("no_video", False), p.get("jobs", 4))
        corpus = stage_enrich(run, features, p.get("data"), p.get("rdap"), p.get("config", DEFAULT_CONFIG))
        stage_link_group_report(run, corpus, p.get("state"), p.get("data"))
        run.status = "done"
    except Exception:
        run.status = "failed"
    run.save()
    return run


def validate_params(data: str | None, features: str | None, runs_dir: str) -> None:
    if not data and not features:
        raise ValueError("give either a data folder or a features folder")
    if data:
        if not os.path.isdir(data):
            raise ValueError(f"data folder not found: {data}")
        d, r = os.path.realpath(data), os.path.realpath(runs_dir)
        if r == d or r.startswith(d + os.sep):
            raise ValueError("the runs folder must not be inside the data folder (data is read only)")
    if features and not os.path.isdir(features):
        raise ValueError(f"features folder not found: {features}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="ftf.pipeline", description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", help="folder of raw materials (read only)")
    ap.add_argument("--features", help="folder of feature records, instead of --data extraction")
    ap.add_argument("--rdap", help="saved RDAP results (domain -> registration data)")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--state", default=DEFAULT_STATE, help="campaign registry kept across runs")
    ap.add_argument("--runs", default=DEFAULT_RUNS)
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    try:
        validate_params(a.data, a.features, a.runs)
    except ValueError as exc:
        sys.exit(str(exc))
    run = new_run(a.runs, dict(data=a.data and os.path.abspath(a.data),
                               features=a.features and os.path.abspath(a.features),
                               rdap=a.rdap, config=a.config, state=a.state, no_video=a.no_video, jobs=a.jobs))
    execute(run)
    for st in run.stages:
        print(f"{st.name:8s} {st.status:8s} {st.seconds or 0:6.1f}s  {json.dumps(st.outputs, ensure_ascii=False)[:160]}")
    print(f"run {run.id}: {run.status} -> {run.dir}")
    sys.exit(0 if run.status == "done" else 1)


if __name__ == "__main__":
    main()
