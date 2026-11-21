"""HTTP API for the front end.

  .venv/bin/uvicorn ftf.api:app --reload --port 8000
  open http://localhost:8000/docs   (interactive OpenAPI documentation)

Everything the front end shows comes from a pipeline run (see ftf/pipeline.py):
runs/<run_id>/ holds one folder per stage, and this API reads those artifacts.
Starting a run, uploading a new material to assign and starting an Ad Library
discovery run are the only endpoints that do work; they run in the background
and are polled.

Environment:
  FTF_RUNS_DIR       where runs are stored (default ./runs)
  FTF_ALLOWED_ROOTS  colon-separated folders a run may read from; unset = any folder
  FTF_CORS_ORIGINS   comma-separated origins allowed to call the API (default *)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ftf import pipeline
from ftf.graph import LEVELS, Config

HERE = pipeline.HERE
RUNS_DIR = os.path.abspath(os.environ.get("FTF_RUNS_DIR", pipeline.DEFAULT_RUNS))
ALLOWED_ROOTS = [os.path.realpath(p) for p in os.environ.get("FTF_ALLOWED_ROOTS", "").split(":") if p]
DATABASE_URL = os.environ.get("FTF_DATABASE_URL") or None   # None: ftf.storage.sql.default_url() (SQLite under data/)
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

Level = Literal["page", "campaign", "operator", "tooling"]

app = FastAPI(
    title="Follow the Fake API",
    version="0.1.0",
    description="Links scam ads and landing pages into campaigns. Every result is traceable to a pipeline "
                "stage and to the evidence that produced it.")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("FTF_CORS_ORIGINS", "*").split(","),
                   allow_methods=["*"], allow_headers=["*"])

_worker = ThreadPoolExecutor(max_workers=1)    # one pipeline run at a time
_lock = threading.Lock()


# ---------------------------------------------------------------- helpers

def _run_dir(run_id: str) -> str:
    d = os.path.realpath(os.path.join(RUNS_DIR, run_id))
    if not d.startswith(os.path.realpath(RUNS_DIR) + os.sep) or not os.path.isfile(os.path.join(d, "run.json")):
        raise HTTPException(404, f"run not found: {run_id}")
    return d


def _json(path: str):
    if not os.path.exists(path):
        raise HTTPException(404, f"not produced yet: {os.path.basename(path)}")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _graph(run_id: str) -> dict:
    return _json(os.path.join(_run_dir(run_id), "05_group", "graph.json"))


def _check_root(path: str | None) -> str | None:
    if not path:
        return None
    real = os.path.realpath(path)
    if ALLOWED_ROOTS and not any(real == r or real.startswith(r + os.sep) for r in ALLOWED_ROOTS):
        raise HTTPException(403, f"path not under FTF_ALLOWED_ROOTS: {path}")
    return real


def _nodes(graph: dict) -> dict[str, dict]:
    return {n["id"]: n for n in graph["nodes"]}


def _top_families(edge: dict, n: int = 3) -> list[str]:
    return [h["family"] for h in sorted(edge["hits"], key=lambda h: -h["contribution"]) if h["contribution"] > 0][:n]


# ---------------------------------------------------------------- models

class RunRequest(BaseModel):
    data: str | None = Field(None, description="folder of raw materials (read only), e.g. the organizer's folder")
    features: str | None = Field(None, description="folder of feature records, instead of extracting from `data`")
    rdap: str | None = Field(None, description="saved RDAP results (domain -> registration data)")
    no_video: bool = Field(False, description="skip video decoding (faster)")
    keep_registry: bool = Field(True, description="reuse and update the campaign registry (stable campaign ids)")


class DiscoverRequest(BaseModel):
    keywords: list[str] = Field(default_factory=lambda: ["inwestycja", "zarabiaj", "kasyno"],
                                description="search terms for the Meta Ad Library")
    country: str = "PL"
    days: int = 14
    max_total: int = 100
    no_video: bool = True


# ---------------------------------------------------------------- meta

@app.get("/api/health", tags=["meta"])
def health() -> dict:
    return {"status": "ok", "runs_dir": RUNS_DIR,
            "examples": os.path.join(HERE, "tests", "fixtures", "materials"),
            "discover_features": os.path.join(HERE, "data", "discover", "features")}


# Built-in demo interface (single static page, no build step): http://localhost:8000/
app.mount("/ui", StaticFiles(directory=os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"), html=True),
          name="ui")


@app.get("/", include_in_schema=False)
def index() -> RedirectResponse:
    return RedirectResponse("/ui/")


@app.get("/api/pipeline", tags=["meta"], summary="The pipeline stages, in order, with their artifacts")
def pipeline_definition() -> dict:
    artifacts = {"ingest": ["01_ingest/items.json"], "extract": ["02_extract/features/"],
                 "enrich": ["03_enrich/corpus.json"], "link": ["04_link/stats.json"],
                 "group": ["05_group/graph.json", "05_group/state.json"],
                 "report": ["06_report/report.md", "06_report/explanations.json"]}
    return {"stages": [dict(name=n, title=t, artifacts=artifacts[n]) for n, t in pipeline.STAGES],
            "levels": [dict(name="page", meaning="the same page re-hosted"),
                       dict(name="campaign", meaning="the same campaign"),
                       dict(name="operator", meaning="the same operator account"),
                       dict(name="tooling", meaning="the same kit or platform only")]}


@app.get("/api/relations", tags=["meta"], summary="Relation families: what can link two items, and how strongly")
def relations() -> list[dict]:
    cfg = Config.load(pipeline.DEFAULT_CONFIG)
    return [dict(name=f.name, tier=f.tier, kind=f.kind, weight=f.weight, corroboration_only=f.corroboration_only,
                 identifier=f.identifier, conflict_features=list(f.conflict_features), veto=f.conflict_veto,
                 features=list(f.features), source=f.source, description=f.describe)
            for f in cfg.families.values()]


# ---------------------------------------------------------------- runs

@app.post("/api/runs", tags=["runs"], status_code=202, summary="Start a pipeline run (background)")
def start_run(req: RunRequest) -> dict:
    data, features = _check_root(req.data), _check_root(req.features)
    try:
        pipeline.validate_params(data, features, RUNS_DIR)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    run = pipeline.new_run(RUNS_DIR, dict(
        data=data, features=features, rdap=_check_root(req.rdap), config=pipeline.DEFAULT_CONFIG,
        state=pipeline.DEFAULT_STATE if req.keep_registry else None, no_video=req.no_video, jobs=4,
        database=_database_url()))
    _worker.submit(pipeline.execute, run)
    return {"id": run.id, "status": run.status, "poll": f"/api/runs/{run.id}"}


@app.get("/api/runs", tags=["runs"], summary="All runs, newest first")
def list_runs() -> list[dict]:
    out = []
    if os.path.isdir(RUNS_DIR):
        for rid in sorted(os.listdir(RUNS_DIR), reverse=True):
            p = os.path.join(RUNS_DIR, rid, "run.json")
            if os.path.isfile(p):
                r = json.load(open(p, encoding="utf-8"))
                group = next((s for s in r["stages"] if s["name"] == "group"), {})
                out.append(dict(id=r["id"], created_at=r["created_at"], status=r["status"],
                                source=r["params"].get("data") or r["params"].get("features"),
                                campaigns=(group.get("outputs") or {}).get("campaign")))
    return out


@app.get("/api/runs/{run_id}", tags=["runs"], summary="Run status and the data flow through every stage")
def get_run(run_id: str) -> dict:
    return _json(os.path.join(_run_dir(run_id), "run.json"))


@app.get("/api/runs/{run_id}/artifacts/{path:path}", tags=["runs"], summary="Download a stage artifact")
def get_artifact(run_id: str, path: str):
    d = _run_dir(run_id)
    real = os.path.realpath(os.path.join(d, path))
    if not real.startswith(d + os.sep) or not os.path.isfile(real):
        raise HTTPException(404, "artifact not found")
    if real.endswith(".md"):
        return PlainTextResponse(open(real, encoding="utf-8").read(), media_type="text/markdown")
    return FileResponse(real)


# ---------------------------------------------------------------- database: materials across runs

def _database_url() -> str:
    from ftf.storage.sql import default_url
    return DATABASE_URL or default_url()


def _db():
    from ftf.storage.sql import open_store
    return open_store(_database_url())


@app.get("/api/materials", tags=["database"], summary="Materials collected so far, from every source")
def list_materials(source: str | None = None, limit: int = 500) -> dict:
    from ftf.models.records import Source
    try:
        src = Source(source) if source else None
    except ValueError:
        raise HTTPException(400, f"unknown source: {source}")
    rows = _db().materials(src)
    counts: dict[str, int] = {}
    for m in rows:
        counts[m.source.value] = counts.get(m.source.value, 0) + 1
    return {"total": len(rows), "by_source": counts, "materials": [m.model_dump(mode="json") for m in rows[:limit]]}


@app.get("/api/materials/{material_id:path}/history", tags=["database"],
         summary="Which campaign a material belonged to in every run (newest first)")
def material_history(material_id: str, level: Level = "campaign") -> dict:
    store = _db()
    material = store.get_material(material_id)
    if material is None:
        raise HTTPException(404, f"material not in the database: {material_id}")
    return {"material": material.model_dump(mode="json"),
            "history": [h.model_dump(mode="json") for h in store.material_history(material_id, level)]}


# ---------------------------------------------------------------- results

@app.get("/api/runs/{run_id}/campaigns", tags=["results"], summary="Groups at one link level")
def campaigns(run_id: str, level: Level = "campaign") -> dict:
    g = _graph(run_id)
    nodes = _nodes(g)
    lv = g["levels"][level]
    groups = [dict(id=gr["id"], size=len(gr["members"]), confidence=gr["confidence"], score=gr["score"],
                   families=gr["families"], representative=gr.get("representative"),
                   weakest_link=gr.get("weakest_link"),
                   members=[dict(id=m, title=nodes[m]["title"], domain=nodes[m]["domain"]) for m in gr["members"]])
              for gr in lv["groups"]]
    return {"level": level, "groups": groups,
            "unlinked": [dict(id=m, title=nodes[m]["title"], domain=nodes[m]["domain"]) for m in lv["singletons"]],
            "registry_events": lv["events"], "cut_by_guard": lv["cut_by_guard"]}


@app.get("/api/runs/{run_id}/campaigns/{group_id}", tags=["results"],
         summary="One group: members and every link between them with its evidence")
def campaign(run_id: str, group_id: str, level: Level = "campaign") -> dict:
    g = _graph(run_id)
    lv = g["levels"][level]
    gr = next((x for x in lv["groups"] if x["id"] == group_id), None)
    if gr is None:
        raise HTTPException(404, f"group not found at level {level}: {group_id}")
    ms = set(gr["members"])
    nodes = _nodes(g)
    links = [e for e in lv["edges"] if e["linked"] and e["a"] in ms and e["b"] in ms]
    return {**gr, "level": level, "members": [nodes[m] for m in gr["members"]], "links": links}


@app.get("/api/runs/{run_id}/graph", tags=["results"], summary="Nodes and edges for a graph view")
def graph(run_id: str, level: Level = "campaign", linked_only: bool = True) -> dict:
    g = _graph(run_id)
    lv = g["levels"][level]
    group_of = {m: gr["id"] for gr in lv["groups"] for m in gr["members"]}
    edges = [dict(source=e["a"], target=e["b"], weight=e["weight"], linked=e["linked"],
                  primary=e["primary"], conflict=e["conflict"], families=_top_families(e))
             for e in lv["edges"] if e["linked"] or not linked_only]
    nodes = [dict(id=n["id"], label=n["title"] or n["id"], domain=n["domain"], group=group_of.get(n["id"]))
             for n in g["nodes"]]
    return {"level": level, "nodes": nodes, "edges": edges}


@app.get("/api/runs/{run_id}/links", tags=["results"], summary="Why two items are (not) linked")
def link(run_id: str, a: str, b: str, level: Level = "campaign") -> dict:
    lv = _graph(run_id)["levels"][level]
    e = next((x for x in lv["edges"] if {x["a"], x["b"]} == {a, b}), None)
    if e is None:
        return {"a": a, "b": b, "level": level, "linked": False, "weight": 0, "hits": [],
                "explanation": "no shared evidence"}
    return {**e, "level": level}


@app.get("/api/runs/{run_id}/items", tags=["results"], summary="All items of a run")
def items(run_id: str) -> list[dict]:
    return _graph(run_id)["nodes"]


@app.get("/api/runs/{run_id}/items/{item_id:path}", tags=["results"],
         summary="Trace one item through the pipeline: input files, features, enrichment, links, groups")
def item(run_id: str, item_id: str) -> dict:
    d = _run_dir(run_id)
    g = _graph(run_id)
    if item_id not in _nodes(g):
        raise HTTPException(404, f"item not found: {item_id}")
    ingest = []
    if os.path.exists(os.path.join(d, "01_ingest", "items.json")):
        ingest = [r for r in _json(os.path.join(d, "01_ingest", "items.json")) if r["id"] == item_id]
    run = _json(os.path.join(d, "run.json"))
    features_dir = run["params"].get("features") or os.path.join(d, "02_extract", "features")
    record = {}
    rec_path = os.path.join(features_dir, item_id.replace("/", "__") + ".json")
    if os.path.exists(rec_path):
        record = _json(rec_path)
    enrich = _json(os.path.join(d, "03_enrich", "corpus.json"))["items"].get(item_id, {})
    per_level = {}
    for level in LEVELS:
        lv = g["levels"][level]
        grp = next((gr for gr in lv["groups"] if item_id in gr["members"]), None)
        edges = sorted((e for e in lv["edges"] if item_id in (e["a"], e["b"])), key=lambda e: -e["weight"])
        per_level[level] = dict(group=grp and {"id": grp["id"], "size": len(grp["members"])},
                                links=[dict(other=e["b"] if e["a"] == item_id else e["a"], weight=e["weight"],
                                            linked=e["linked"], conflict=e["conflict"], families=_top_families(e))
                                       for e in edges[:15]])
    return {"id": item_id,
            "1_input": ingest[0] if ingest else {"sources": record.get("sources")},
            "2_features": {"title": record.get("title"), "errors": record.get("errors", []),
                           "features": record.get("features", {})},
            "3_enrichment": enrich,
            "4_5_links_and_groups": per_level}


# ---------------------------------------------------------------- explanations (Polish)

_corpus_cache: dict[str, object] = {}


def _explanations(run_id: str) -> dict:
    return _json(os.path.join(_run_dir(run_id), "06_report", "explanations.json"))


def _run_corpus(run_id: str):
    """Rebuild the run's corpus (cached) to explain pairs that were not precomputed."""
    if run_id not in _corpus_cache:
        from ftf.run import make_corpus
        d = _run_dir(run_id)
        p = _json(os.path.join(d, "run.json"))["params"]
        features = p.get("features") or os.path.join(d, "02_extract", "features")
        if len(_corpus_cache) >= 2:
            _corpus_cache.pop(next(iter(_corpus_cache)))
        _corpus_cache[run_id] = make_corpus(features, p.get("config") or pipeline.DEFAULT_CONFIG, p.get("rdap"),
                                            p.get("data"))
    return _corpus_cache[run_id]


@app.get("/api/runs/{run_id}/explain/link", tags=["explanations"],
         summary="Why two items are (not) linked, in Polish: decisive, supporting, ignored and conflicting evidence")
def explain_link(run_id: str, a: str, b: str, level: Level = "campaign") -> dict:
    ex = _explanations(run_id)["levels"][level]["links"]
    hit = ex.get(f"{a}|{b}") or ex.get(f"{b}|{a}")
    if hit:
        return hit
    g = _graph(run_id)
    nodes = _nodes(g)
    for i in (a, b):
        if i not in nodes:
            raise HTTPException(404, f"item not found: {i}")
    if a == b:
        raise HTTPException(400, "a and b must differ")
    from ftf.explain import Explainer
    p = _json(os.path.join(_run_dir(run_id), "run.json"))["params"]
    cut = any({c["a"], c["b"]} == {a, b} for c in g["levels"][level]["cut_by_guard"])
    return Explainer(_run_corpus(run_id), p.get("data")).link(a, b, level, cut=cut)


@app.get("/api/runs/{run_id}/explain/group/{group_id}", tags=["explanations"],
         summary="What the members of a group share, what holds it together, what keeps the nearest outsider out")
def explain_group(run_id: str, group_id: str, level: Level = "campaign") -> dict:
    gr = _explanations(run_id)["levels"][level]["groups"].get(group_id)
    if gr is None:
        raise HTTPException(404, f"group not found at level {level}: {group_id}")
    return gr


@app.get("/api/runs/{run_id}/explain/item/{item_id:path}", tags=["explanations"],
         summary="Why an item is in its group, or why it stayed alone (per level, or one level)")
def explain_item(run_id: str, item_id: str, level: Level | None = None) -> dict:
    lv = _explanations(run_id)["levels"]
    if item_id not in lv["campaign"]["items"]:
        raise HTTPException(404, f"item not found: {item_id}")
    if level:
        return lv[level]["items"][item_id]
    return {"id": item_id, "levels": {name: lv[name]["items"][item_id] for name in LEVELS}}


# ---------------------------------------------------------------- new material

@app.post("/api/runs/{run_id}/assign", tags=["new material"],
          summary="Upload a new material (HTML, HAR, screenshots, video) and match it against a finished run")
async def assign_upload(run_id: str, files: list[UploadFile] = File(...), no_video: bool = True) -> dict:
    d = _run_dir(run_id)
    run = _json(os.path.join(d, "run.json"))
    if run["status"] != "done":
        raise HTTPException(409, "run is not finished")
    up = os.path.join(d, "uploads", uuid.uuid4().hex[:10])
    item_dir = os.path.join(up, "input", "new")
    os.makedirs(item_dir)
    total = 0
    for f in files:
        name = os.path.basename(f.filename or "file")
        body = await f.read()
        total += len(body)
        if total > MAX_UPLOAD_BYTES:
            shutil.rmtree(up, ignore_errors=True)
            raise HTTPException(413, "upload too large")
        with open(os.path.join(item_dir, name), "wb") as fh:
            fh.write(body)
    return _assign_new(run, d, up, no_video)


def _assign_new(run: dict, run_dir: str, up: str, no_video: bool) -> dict:
    from ftf import extract
    from ftf.graph import Graph, assign
    from ftf.results import assignment_json
    from ftf.run import make_corpus
    new_feats = os.path.join(up, "features")
    records = extract.run(extract.Context(os.path.join(up, "input"), new_feats, not no_video), 1)
    if not records:
        raise HTTPException(422, "no usable material found in the upload")
    new_id = records[0]["id"]
    merged = os.path.join(up, "merged")
    os.makedirs(merged)
    base = run["params"].get("features") or os.path.join(run_dir, "02_extract", "features")
    for f in os.listdir(base):
        if f.endswith(".json"):
            os.symlink(os.path.join(base, f), os.path.join(merged, f))
    uid = "upload__" + os.path.basename(up)
    rec = dict(records[0], id=uid, parent=uid)
    with open(os.path.join(merged, uid + ".json"), "w", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False)
    corpus = make_corpus(merged, run["params"].get("config") or pipeline.DEFAULT_CONFIG, run["params"].get("rdap"),
                         run["params"].get("data"))
    # Match against the groups the run already published (what the front end shows), not a rebuild:
    # adding the new item to the corpus must not reshuffle the existing campaigns.
    from ftf.explain import Explainer
    explainer = Explainer(corpus, None)
    stored = _json(os.path.join(run_dir, "05_group", "graph.json"))["levels"]
    result = {"item": uid, "extracted_from": new_id, "feature_types": sorted(rec.get("features", {})),
              "errors": rec.get("errors", []), "levels": {}}
    for level in LEVELS:
        groups = [g["members"] for g in stored[level]["groups"]] + [[m] for m in stored[level]["singletons"]]
        groups = [[m for m in g if m in corpus.items] for g in groups]
        published = Graph(level, corpus, [], [g for g in groups if g])
        a = assign(uid, published)
        out = assignment_json(a)
        ids = {tuple(g["members"]): g["id"] for g in stored[level]["groups"]}
        out["group_id"] = ids.get(tuple(a.group)) if a.group else None
        out["explanation"] = explainer.assignment(a, published.groups, ids)
        result["levels"][level] = out
    with open(os.path.join(up, "assignment.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    return result


# ---------------------------------------------------------------- discovery (Meta Ad Library)

_discover_jobs: dict[str, dict] = {}


@app.post("/api/discover", tags=["discovery"], status_code=202,
          summary="Search the Meta Ad Library for new ads (background); then start a run on its features")
def start_discover(req: DiscoverRequest) -> dict:
    jid = uuid.uuid4().hex[:8]
    log_dir = os.path.join(RUNS_DIR, "_discover")
    os.makedirs(log_dir, exist_ok=True)
    log = os.path.join(log_dir, f"{jid}.log")
    cmd = [sys.executable, "-m", "ftf.discover.run_once", "--country", req.country, "--days", str(req.days),
           "--max-total", str(req.max_total)] + (["--no-video"] if req.no_video else [])
    for k in req.keywords:
        cmd += ["--keyword", k]
    with _lock:
        fh = open(log, "w", encoding="utf-8")
        proc = subprocess.Popen(cmd, cwd=HERE, stdout=fh, stderr=subprocess.STDOUT)
        _discover_jobs[jid] = dict(id=jid, pid=proc.pid, log=log, proc=proc, keywords=req.keywords)
    return {"id": jid, "poll": f"/api/discover/{jid}",
            "features": os.path.join(HERE, "data", "discover", "features")}


@app.get("/api/discover/{job_id}", tags=["discovery"], summary="Discovery job status and log tail")
def discover_status(job_id: str) -> dict:
    job = _discover_jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "job not found (jobs are kept in memory only)")
    code = job["proc"].poll()
    tail = open(job["log"], encoding="utf-8", errors="replace").read()[-4000:]
    return {"id": job_id, "status": "running" if code is None else ("done" if code == 0 else "failed"),
            "exit_code": code, "keywords": job["keywords"], "log_tail": tail}
