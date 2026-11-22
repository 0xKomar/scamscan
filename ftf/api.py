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

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ftf import pipeline
from ftf.explain import resolve_links
from ftf.graph import LEVELS, Config

HERE = pipeline.HERE
RUNS_DIR = os.path.abspath(os.environ.get("FTF_RUNS_DIR", pipeline.DEFAULT_RUNS))
ALLOWED_ROOTS = [os.path.realpath(p) for p in os.environ.get("FTF_ALLOWED_ROOTS", "").split(":") if p]
DATABASE_URL = os.environ.get("FTF_DATABASE_URL") or None  # None: ftf.storage.sql.default_url() (SQLite under data/)
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

Level = Literal["page", "campaign", "operator", "tooling"]

app = FastAPI(
    title="Follow the Fake API",
    version="0.1.0",
    description="Links scam ads and landing pages into campaigns. Every result is traceable to a pipeline "
    "stage and to the evidence that produced it.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("FTF_CORS_ORIGINS", "*").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

_worker = ThreadPoolExecutor(max_workers=1)  # one pipeline run at a time
_lock = threading.Lock()


# ---------------------------------------------------------------- helpers


def _run_dir(run_id: str) -> str:
    d = os.path.realpath(os.path.join(RUNS_DIR, run_id))
    if not d.startswith(os.path.realpath(RUNS_DIR) + os.sep) or not os.path.isfile(os.path.join(d, "run.json")):
        raise HTTPException(404, f"run not found: {run_id}")
    return d


_JSON_CACHE: dict[str, tuple[float, int, object]] = {}
_JSON_CACHE_MAX = 8


def _json(path: str):
    """Parsed JSON artifact, cached while the file is unchanged (graph.json and explanations.json are large)."""
    if not os.path.exists(path):
        raise HTTPException(404, f"not produced yet: {os.path.basename(path)}")
    st = os.stat(path)
    hit = _JSON_CACHE.get(path)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if len(_JSON_CACHE) >= _JSON_CACHE_MAX:
        _JSON_CACHE.pop(next(iter(_JSON_CACHE)))
    _JSON_CACHE[path] = (st.st_mtime, st.st_size, data)
    return data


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
    rdap_offline: bool = Field(True, description="registration dates from the local RDAP cache (no network)")
    rdap_live: bool = Field(
        False, description="also look up uncached domains over RDAP (domain names leave the machine)"
    )


class DiscoverRequest(BaseModel):
    keywords: list[str] = Field(
        default_factory=lambda: ["inwestycja", "zarabiaj", "kasyno"], description="search terms for the Meta Ad Library"
    )
    country: str = "PL"
    days: int = 14
    max_total: int = 100
    no_video: bool = False
    base_run: str | None = Field(
        None,
        description="run id whose materials new ads are matched against "
        "(e.g. the organizer dataset), so they can join its campaigns",
    )


# ---------------------------------------------------------------- meta


@app.get("/api/health", tags=["meta"])
def health() -> dict:
    return {
        "status": "ok",
        "runs_dir": RUNS_DIR,
        "allowed_roots": ALLOWED_ROOTS or None,
        "examples": os.path.join(HERE, "tests", "fixtures", "materials"),
        "discover_features": os.path.join(HERE, "data", "discover", "features"),
    }


# Built-in demo interface (single static page, no build step): http://localhost:8000/
app.mount(
    "/ui", StaticFiles(directory=os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"), html=True), name="ui"
)


@app.get("/", include_in_schema=False)
def index() -> RedirectResponse:
    return RedirectResponse("/ui/")


@app.get("/api/labels", tags=["meta"], summary="Polish labels for link levels, relation families, feature types")
def labels() -> dict:
    """config/labels_pl.toml as JSON: {levels, families: {name: {label, describe}}, features, values}."""
    from ftf.explain import load_labels

    return load_labels()


@app.get("/api/pipeline", tags=["meta"], summary="The pipeline stages, in order, with their artifacts")
def pipeline_definition() -> dict:
    artifacts = {
        "ingest": ["01_ingest/items.json"],
        "extract": ["02_extract/features/"],
        "enrich": ["03_enrich/corpus.json"],
        "link": ["04_link/stats.json"],
        "group": ["05_group/graph.json", "05_group/state.json"],
        "report": ["06_report/report.md", "06_report/explanations.json"],
    }
    return {
        "stages": [dict(name=n, title=t, artifacts=artifacts[n]) for n, t in pipeline.STAGES],
        "levels": [
            dict(name="page", meaning="the same page re-hosted"),
            dict(name="campaign", meaning="the same campaign"),
            dict(name="operator", meaning="the same operator account"),
            dict(name="tooling", meaning="the same kit or platform only"),
        ],
    }


@app.get("/api/relations", tags=["meta"], summary="Relation families: what can link two items, and how strongly")
def relations() -> list[dict]:
    cfg = Config.load(pipeline.DEFAULT_CONFIG)
    return [
        dict(
            name=f.name,
            tier=f.tier,
            kind=f.kind,
            weight=f.weight,
            corroboration_only=f.corroboration_only,
            identifier=f.identifier,
            conflict_features=list(f.conflict_features),
            veto=f.conflict_veto,
            features=list(f.features),
            source=f.source,
            description=f.describe,
        )
        for f in cfg.families.values()
    ]


# ---------------------------------------------------------------- runs


@app.post("/api/runs", tags=["runs"], status_code=202, summary="Start a pipeline run (background)")
def start_run(req: RunRequest) -> dict:
    data, features = _check_root(req.data), _check_root(req.features)
    try:
        pipeline.validate_params(data, features, RUNS_DIR)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    run = pipeline.new_run(
        RUNS_DIR,
        dict(
            data=data,
            features=features,
            rdap=_check_root(req.rdap),
            config=pipeline.DEFAULT_CONFIG,
            state=pipeline.DEFAULT_STATE if req.keep_registry else None,
            no_video=req.no_video,
            rdap_offline=req.rdap_offline and not req.rdap_live,
            rdap_live=req.rdap_live,
            jobs=0,  # 0: extraction picks the job count (CPU count, at most 8)
            database=_database_url(),
        ),
    )
    _worker.submit(_execute_and_warm, run)
    return {"id": run.id, "status": run.status, "poll": f"/api/runs/{run.id}"}


def _execute_and_warm(run) -> None:
    """Run the pipeline, then build the run's corpus in memory so the first assignment is fast."""
    pipeline.execute(run)
    if run.status == "done":
        try:
            _run_corpus(run.id)
        except (OSError, ValueError, KeyError):  # warming is an optimisation; assignment builds it on demand
            logging.getLogger(__name__).warning("corpus_warmup_failed", exc_info=True)


@app.get("/api/runs", tags=["runs"], summary="All runs, newest first")
def list_runs() -> list[dict]:
    out = []
    if os.path.isdir(RUNS_DIR):
        for rid in sorted(os.listdir(RUNS_DIR), reverse=True):
            p = os.path.join(RUNS_DIR, rid, "run.json")
            if os.path.isfile(p):
                r = json.loads(Path(p).read_text(encoding="utf-8"))
                group = next((s for s in r["stages"] if s["name"] == "group"), {})
                enrich = (next((s for s in r["stages"] if s["name"] == "enrich"), {}).get("outputs")) or {}
                out.append(
                    dict(
                        id=r["id"],
                        created_at=r["created_at"],
                        status=r["status"],
                        source=r["params"].get("data") or r["params"].get("features"),
                        campaigns=(group.get("outputs") or {}).get("campaign"),
                        # how many items got a domain registration date (RDAP), out of all items
                        registration_dates=enrich.get("items_with_registration_date"),
                        items=enrich.get("items"),
                    )
                )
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
    except ValueError as exc:
        raise HTTPException(400, f"unknown source: {source}") from exc
    rows = _db().materials(src)
    counts: dict[str, int] = {}
    for m in rows:
        counts[m.source.value] = counts.get(m.source.value, 0) + 1
    return {"total": len(rows), "by_source": counts, "materials": [m.model_dump(mode="json") for m in rows[:limit]]}


@app.get(
    "/api/materials/{material_id:path}/history",
    tags=["database"],
    summary="Which campaign a material belonged to in every run (newest first)",
)
def material_history(material_id: str, level: Level = "campaign") -> dict:
    store = _db()
    material = store.get_material(material_id)
    if material is None:
        raise HTTPException(404, f"material not in the database: {material_id}")
    return {
        "material": material.model_dump(mode="json"),
        "history": [h.model_dump(mode="json") for h in store.material_history(material_id, level)],
    }


# ---------------------------------------------------------------- results


def _group_shape(gr: dict, edges: list[dict]) -> dict:
    """representative / weakest_link of a stored group; recomputed from the stored edges for graphs
    written before these fields existed (same rule as ftf.engine.grouping.group_shape)."""
    if gr.get("representative") is not None:
        return {"representative": gr["representative"], "weakest_link": gr.get("weakest_link")}
    ms = set(gr["members"])
    inside = [e for e in edges if e.get("linked") and e["a"] in ms and e["b"] in ms]
    if not inside:
        return {"representative": gr["members"][0] if gr["members"] else None, "weakest_link": None}
    strength: dict[str, float] = dict.fromkeys(ms, 0.0)
    for e in inside:
        strength[e["a"]] += e["weight"]
        strength[e["b"]] += e["weight"]
    rep = max(sorted(ms), key=lambda m: round(strength[m], 3))
    return {"representative": rep, "weakest_link": round(min(e["weight"] for e in inside), 3)}


@app.get("/api/runs/{run_id}/campaigns", tags=["results"], summary="Groups at one link level")
def campaigns(run_id: str, level: Level = "campaign") -> dict:
    g = _graph(run_id)
    nodes = _nodes(g)
    lv = g["levels"][level]
    d = _run_dir(run_id)
    run = _json(os.path.join(d, "run.json"))

    def thumb(m):
        return _media_url(run_id, m, 0) if m and _item_media(d, run, m) else None

    shapes = {gr["id"]: _group_shape(gr, lv["edges"]) for gr in lv["groups"]}
    groups = [
        dict(
            id=gr["id"],
            size=len(gr["members"]),
            confidence=gr["confidence"],
            score=gr["score"],
            families=gr["families"],
            representative=shapes[gr["id"]]["representative"],
            weakest_link=shapes[gr["id"]]["weakest_link"],
            thumbnail=thumb(shapes[gr["id"]]["representative"] or gr["members"][0]),
            members=[dict(id=m, title=nodes[m]["title"], domain=nodes[m]["domain"]) for m in gr["members"]],
        )
        for gr in lv["groups"]
    ]
    return {
        "level": level,
        "groups": groups,
        "unlinked": [dict(id=m, title=nodes[m]["title"], domain=nodes[m]["domain"]) for m in lv["singletons"]],
        "registry_events": lv["events"],
        "cut_by_guard": lv["cut_by_guard"],
    }


@app.get(
    "/api/runs/{run_id}/campaigns/{group_id}",
    tags=["results"],
    summary="One group: members and every link between them with its evidence",
)
def campaign(run_id: str, group_id: str, level: Level = "campaign") -> dict:
    g = _graph(run_id)
    lv = g["levels"][level]
    gr = next((x for x in lv["groups"] if x["id"] == group_id), None)
    if gr is None:
        raise HTTPException(404, f"group not found at level {level}: {group_id}")
    ms = set(gr["members"])
    nodes = _nodes(g)
    links = [e for e in lv["edges"] if e["linked"] and e["a"] in ms and e["b"] in ms]
    per, timeline = _evidence(run_id, _run_dir(run_id), gr["members"])
    return {
        **gr,
        "level": level,
        "members": [{**nodes[m], **per[m]} for m in gr["members"]],
        "links": links,
        "timeline": timeline,
    }


@app.get("/api/runs/{run_id}/graph", tags=["results"], summary="Nodes and edges for a graph view")
def graph(run_id: str, level: Level = "campaign", linked_only: bool = True) -> dict:
    g = _graph(run_id)
    lv = g["levels"][level]
    group_of = {m: gr["id"] for gr in lv["groups"] for m in gr["members"]}
    edges = [
        dict(
            source=e["a"],
            target=e["b"],
            weight=e["weight"],
            linked=e["linked"],
            primary=e["primary"],
            conflict=e["conflict"],
            families=_top_families(e),
        )
        for e in lv["edges"]
        if e["linked"] or not linked_only
    ]
    nodes = [
        dict(id=n["id"], label=n["title"] or n["id"], domain=n["domain"], group=group_of.get(n["id"]))
        for n in g["nodes"]
    ]
    return {"level": level, "nodes": nodes, "edges": edges}


@app.get("/api/runs/{run_id}/links", tags=["results"], summary="Why two items are (not) linked")
def link(run_id: str, a: str, b: str, level: Level = "campaign") -> dict:
    lv = _graph(run_id)["levels"][level]
    e = next((x for x in lv["edges"] if {x["a"], x["b"]} == {a, b}), None)
    if e is None and lv.get("edges_omitted"):
        # graph.json keeps only pairs with primary evidence; recompute any other pair from the run's corpus
        from ftf.engine.evidence import edge_at
        from ftf.results import edge_json

        corpus = _run_corpus(run_id)
        if a in corpus.items and b in corpus.items and a != b:
            x, y = sorted((a, b))
            live = edge_at(corpus.items[x], corpus.items[y], level, corpus)
            if live.hits:
                e = edge_json(live)
    if e is None:
        return {
            "a": a,
            "b": b,
            "level": level,
            "linked": False,
            "weight": 0,
            "hits": [],
            "explanation": "no shared evidence",
        }
    return {**e, "level": level}


@app.get("/api/runs/{run_id}/items", tags=["results"], summary="All items of a run")
def items(run_id: str) -> list[dict]:
    return _graph(run_id)["nodes"]


@app.get(
    "/api/runs/{run_id}/items/{item_id:path}",
    tags=["results"],
    summary="Trace one item through the pipeline: input files, features, enrichment, links, groups",
)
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
        per_level[level] = dict(
            group=grp and {"id": grp["id"], "size": len(grp["members"])},
            links=[
                dict(
                    other=e["b"] if e["a"] == item_id else e["a"],
                    weight=e["weight"],
                    linked=e["linked"],
                    conflict=e["conflict"],
                    families=_top_families(e),
                )
                for e in edges[:15]
            ],
        )
    return {
        "id": item_id,
        "1_input": ingest[0] if ingest else {"sources": record.get("sources")},
        "2_features": {
            "title": record.get("title"),
            "errors": record.get("errors", []),
            "features": record.get("features", {}),
        },
        "3_enrichment": enrich,
        "4_5_links_and_groups": per_level,
        "signals": _item_signals(record, enrich.get("registered")),
    }


def _item_signals(record: dict, registered: str | None) -> dict:
    """Warning signals of a stored material (ftf.explain.signals), from its feature record."""
    from ftf.engine.items import item_from_record
    from ftf.explain import signals

    if not record:
        return signals("", "", None, registered)
    it = item_from_record(record)
    return signals(it.title, it.text, it.features, registered)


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
        _corpus_cache[run_id] = make_corpus(
            features,
            p.get("config") or pipeline.DEFAULT_CONFIG,
            p.get("rdap"),
            p.get("data"),
            rdap_offline=bool(p.get("rdap_offline") or p.get("rdap_live")),
        )
    return _corpus_cache[run_id]


@app.get(
    "/api/runs/{run_id}/explain/link",
    tags=["explanations"],
    summary="Why two items are (not) linked, in Polish: decisive, supporting, ignored and conflicting evidence",
)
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
    cut = next(
        (c.get("reason", "bridge") for c in g["levels"][level]["cut_by_guard"] if {c["a"], c["b"]} == {a, b}), None
    )
    return Explainer(_run_corpus(run_id), p.get("data")).link(a, b, level, cut=cut)


@app.get(
    "/api/runs/{run_id}/explain/group/{group_id}",
    tags=["explanations"],
    summary="What the members of a group share, what holds it together, what keeps the nearest outsider out",
)
def explain_group(run_id: str, group_id: str, level: Level = "campaign") -> dict:
    lv = _explanations(run_id)["levels"][level]
    gr = lv["groups"].get(group_id)
    if gr is None:
        raise HTTPException(404, f"group not found at level {level}: {group_id}")
    return resolve_links(gr, lv["links"])


@app.get(
    "/api/runs/{run_id}/explain/item/{item_id:path}",
    tags=["explanations"],
    summary="Why an item is in its group, or why it stayed alone (per level, or one level)",
)
def explain_item(run_id: str, item_id: str, level: Level | None = None) -> dict:
    lv = _explanations(run_id)["levels"]
    if item_id not in lv["campaign"]["items"]:
        raise HTTPException(404, f"item not found: {item_id}")
    if level:
        return resolve_links(lv[level]["items"][item_id], lv[level]["links"])
    return {
        "id": item_id,
        "levels": {name: resolve_links(lv[name]["items"][item_id], lv[name]["links"]) for name in LEVELS},
    }


# ---------------------------------------------------------------- new material

_UNSAFE = re.compile(r"[^\w.\- ]+")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)
_HOSTLIKE = re.compile(r"^[\w-]+(\.[\w-]+)+(:\d+)?([/?#].*)?$")


def _safe_part(s: str, limit: int = 80) -> str:
    """A safe path part of at most `limit` characters; a long name is shortened before its extension,
    so "very long title....html" stays an .html file the extractor recognises."""
    clean = _UNSAFE.sub("_", s).strip(" .") or "_"
    if len(clean) <= limit:
        return clean
    stem, ext = os.path.splitext(clean)
    ext = ext if 1 < len(ext) <= 12 else ""
    stem2, ext2 = os.path.splitext(stem)  # "page.html.pobrane": keep both suffixes
    if ext and ext2.lower() in (".html", ".htm", ".mhtml", ".har", ".js", ".css"):
        stem, ext = stem2, ext2 + ext
    return stem[: limit - len(ext)].rstrip(" .") + ext


def _upload_rel(filename: str | None, k: int, separate: bool) -> list[str]:
    """Where an uploaded file goes under input/: its folder prefix (a folder upload) names the material;
    loose files form one material `new`, or one material each with `separate`."""
    parts = [_safe_part(p) for p in re.split(r"[\\/]+", filename or "") if p not in ("", ".", "..")] or ["file"]
    if len(parts) > 1:
        return parts
    if separate:
        return [f"m{k:02d}_{os.path.splitext(parts[0])[0][:40]}", parts[0]]
    return ["new", parts[0]]


def _url_record(text: str, uid: str) -> dict:
    """A minimal feature record from a pasted URL, domain or product name. Nothing is fetched:
    the record holds only what the string itself says (domain, registered domain, TLD, path
    pattern, parameter names and numeric ad ids, via the extractor's URL helper)."""
    from urllib.parse import urlparse

    from ftf.extractor.common import Record
    from ftf.extractor.urls import url_features

    s = text.strip()
    rec = Record(uid, uid)
    if _SCHEME.match(s) or _HOSTLIKE.match(s):
        url = s if _SCHEME.match(s) else "https://" + s
        url_features(rec, [url])
        host = urlparse(url).netloc.lower().split(":")[0]
        rec.info["title"] = host
        rec.texts.append(host)
        rec.source("url", urlparse(url)._replace(query="", fragment="").geturl())
        rec.info["notes"].append("record built from a pasted URL; the page was not opened")
    else:
        rec.info["title"] = s[:200]
        rec.texts.append(s)
        rec.add("offer_name", s)
        rec.source("text", s[:200])
        rec.info["notes"].append("record built from a pasted product or offer name")
    out = rec.to_json()
    out["features"] = {t: sorted(v) for t, v in rec.features.items()}
    return out


@app.post(
    "/api/runs/{run_id}/assign",
    tags=["new material"],
    summary="Upload new materials (files and/or pasted URLs, domains or product names) and match them "
    "against a finished run; new materials linked only to each other come back as a proposed campaign",
)
async def assign_upload(
    run_id: str,
    files: Annotated[list[UploadFile] | None, File()] = None,
    urls: Annotated[list[str] | None, Form()] = None,
    separate: bool = False,
    no_video: bool = False,
    fetch: bool = False,
) -> dict:
    """`files`: one material by default; a folder prefix in the file name (`matA/page.html`, as a folder upload
    sends it) makes one material per folder; `separate=true` makes every loose file its own material.
    `urls`: each line is one more material built from the string alone (the URL is never opened).
    `fetch=true` (explicit opt-in): each pasted URL is opened once in headless Chromium (`ftf/capture.py`:
    public hosts only, no downloads) and saved as HTML + HAR + screenshot, which the normal extractor reads;
    when the capture fails the line falls back to the string-only record."""
    d = _run_dir(run_id)
    run = _json(os.path.join(d, "run.json"))
    if run["status"] != "done":
        raise HTTPException(409, "run is not finished")
    lines = [u.strip() for text in (urls or []) for u in text.splitlines() if u.strip()][:200]
    if not files and not lines:
        raise HTTPException(400, "send files or urls")
    up = os.path.join(d, "uploads", uuid.uuid4().hex[:10])
    os.makedirs(os.path.join(up, "input"))
    total = 0
    for k, f in enumerate(files or []):
        body = await f.read()
        total += len(body)
        if total > MAX_UPLOAD_BYTES:
            shutil.rmtree(up, ignore_errors=True)
            raise HTTPException(413, "upload too large")
        dest = os.path.realpath(os.path.join(up, "input", *_upload_rel(f.filename, k, separate)))
        if not dest.startswith(os.path.realpath(up) + os.sep):
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(body)
    from ftf.extractor import safety

    archives = safety.expand_archives(os.path.join(up, "input"))  # safe ZIP unpacking (size, count, path guards)
    captures = []
    if fetch:
        lines, captures = await asyncio.to_thread(_fetch_urls, lines, os.path.join(up, "input"))
    out = _assign_new(run, d, up, no_video, lines)
    out["archives"] = archives
    out["captures"] = captures
    return out


MAX_FETCH = 10


def _fetch_urls(lines: list[str], input_dir: str) -> tuple[list[str], list[dict]]:
    """Open up to MAX_FETCH pasted URLs (ftf/capture.py) into `input_dir/fetched_urlNN/`. Returns the lines
    still to be handled as strings (names, failed captures, over the limit) and one report per attempt."""
    from ftf.capture import capture

    left, report = [], []
    for k, line in enumerate(lines):
        if not (_SCHEME.match(line) or _HOSTLIKE.match(line)) or len(report) >= MAX_FETCH:
            left.append(line)
            continue
        dest = os.path.join(input_dir, f"fetched_url{k:02d}")
        try:
            info = capture(line, dest)
            report.append(
                {
                    "url": line,
                    "ok": True,
                    "material": f"fetched_url{k:02d}",
                    **{x: info.get(x) for x in ("final", "status", "title", "redirects", "saved", "seconds", "errors")},
                }
            )
        except Exception as e:  # noqa: BLE001 - CaptureError, Playwright or browser start failure: fall back
            shutil.rmtree(dest, ignore_errors=True)
            report.append(
                {"url": line, "ok": False, "error": str(e).splitlines()[0][:300] if str(e) else type(e).__name__}
            )
            left.append(line)
    return left, report


def _assign_new(run: dict, run_dir: str, up: str, no_video: bool, lines: list[str] | None = None) -> dict:
    from ftf import extract
    from ftf.engine.items import attach_visual_ids, item_from_record
    from ftf.explain import Explainer
    from ftf.graph import Graph, assign, build_graph, confidence_label, group_shape, score_group
    from ftf.results import assignment_json
    from ftf.run import enrich_items

    tag = os.path.basename(up)
    records = []
    if any(os.scandir(os.path.join(up, "input"))):
        for r in extract.run(extract.Context(os.path.join(up, "input"), os.path.join(up, "features"), not no_video), 2):
            uid = f"upload__{tag}__{_safe_part(r['id'].replace('/', '__'))}"
            kind = "url_fetched" if r["id"].startswith("fetched_url") else "files"
            records.append((dict(r, id=uid, parent=uid), r["id"], kind))
    for k, line in enumerate(lines or []):
        uid = f"upload__{tag}__url{k:02d}"
        records.append(
            (_url_record(line, uid), line, "url" if _SCHEME.match(line) or _HOSTLIKE.match(line) else "name")
        )
    if not records:
        shutil.rmtree(up, ignore_errors=True)
        raise HTTPException(422, "no usable material found in the upload")
    # the new records are kept with the upload (media and history read them from here)
    merged = os.path.join(up, "merged")
    os.makedirs(merged, exist_ok=True)
    for rec, _, _ in records:
        with open(os.path.join(merged, rec["id"] + ".json"), "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False)
    # the run's corpus is built once and cached; new material is added to it, not rebuilt with it
    base = _run_corpus(run["id"])
    params = run["params"]
    new_items = [item_from_record(rec) for rec, _, _ in records]
    enrich_items(new_items, params.get("rdap"), params.get("data"), False, bool(params.get("rdap_offline")))
    scoring = base.cfg.scoring
    attach_visual_ids(
        new_items, base.visual_pool, scoring["phash_max_distance"], scoring.get("visual_pair_max_distance", 12)
    )
    corpus = base.extend(new_items)
    new_ids = [rec["id"] for rec, _, _ in records if rec["id"] in corpus.items]
    # Match against the groups the run already published (what the front end shows), not a rebuild:
    # adding the new items to the corpus must not reshuffle the existing campaigns.
    explainer = Explainer(corpus, None)
    stored = _json(os.path.join(run_dir, "05_group", "graph.json"))["levels"]
    from ftf.explain import signals

    items_out = []
    for rec, source_id, kind in records:
        it = corpus.items.get(rec["id"])
        sig = (
            signals(it.title, it.text, it.features, it.registered.isoformat() if it.registered else None)
            if it
            else signals(rec.get("title", ""), rec.get("text", ""), rec.get("features"))
        )
        items_out.append(
            {
                "item": rec["id"],
                "extracted_from": source_id,
                "input": kind,
                "title": rec.get("title", ""),
                "feature_types": sorted(rec.get("features", {})),
                "errors": rec.get("errors", []),
                "risk_flags": rec.get("risk_flags", []),
                "intake": rec.get("intake"),
                "signals": sig,
                "media": [
                    _media_url(run["id"], rec["id"], n) for n in range(len(_item_media(run_dir, run, rec["id"])))
                ],
                "levels": {},
            }
        )
    batch_groups: dict[str, list] = {}
    for level in LEVELS:
        groups = [g["members"] for g in stored[level]["groups"]] + [[m] for m in stored[level]["singletons"]]
        groups = [g for g in ([m for m in g if m in corpus.items] for g in groups) if g]
        published = Graph(level, corpus, [], groups)
        ids = {tuple(g["members"]): g["id"] for g in stored[level]["groups"]}
        decided = {}
        for out_item in items_out:
            uid = out_item["item"]
            if uid not in corpus.items:
                continue
            a = assign(uid, published)
            out = assignment_json(a)
            out["group_id"] = ids.get(tuple(a.group)) if a.group else None
            # a match with a material that has no group yet (e.g. an exact copy of an ungrouped item)
            out["matched_item"] = a.group[0] if a.group and len(a.group) == 1 and a.decision != "new" else None
            out["explanation"] = explainer.assignment(a, published.groups, ids)
            out_item["levels"][level] = out
            decided[uid] = out
        # the new materials among themselves: the engine's own graph over the new items only
        batch_groups[level] = []
        if len(new_ids) > 1:
            g = build_graph(corpus, level, new_ids)
            for members in g.groups:
                if len(members) < 2:
                    continue
                score, fams = score_group(members, g.edges)
                known = sorted({decided[m]["group_id"] or "?" for m in members if decided[m]["decision"] != "new"})
                ms = set(members)
                links = [explainer.link(e.a, e.b, level, e) for e in g.edges if e.linked and e.a in ms and e.b in ms]
                batch_groups[level].append(
                    dict(
                        members=members,
                        size=len(members),
                        score=score,
                        confidence=confidence_label(score),
                        families=fams,
                        **group_shape(members, g.edges, corpus),
                        decision="joins_known" if known else "new_campaign",
                        known_groups=known,
                        links=links,
                    )
                )
    first = items_out[0]
    result = {
        "batch": tag,
        "items": items_out,
        "batch_groups": batch_groups,
        # first material at the top level, as before batch uploads existed
        "item": first["item"],
        "extracted_from": first["extracted_from"],
        "feature_types": first["feature_types"],
        "errors": first["errors"],
        "levels": first["levels"],
    }
    with open(os.path.join(up, "assignment.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    return result


# ---------------------------------------------------------------- evidence: media and timeline

IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def _media_url(run_id: str, item_id: str, n: int) -> str:
    return f"/api/runs/{run_id}/media?item={quote(item_id, safe='')}&n={n}"


def _allowed(real: str) -> bool:
    return not ALLOWED_ROOTS or any(real == r or real.startswith(r + os.sep) for r in ALLOWED_ROOTS)


def _record(run_dir: str, run: dict, item_id: str) -> tuple[dict, list[str]]:
    """The item's feature record and the folders its `sources` paths are relative to."""
    if item_id.startswith("upload__"):
        tag = item_id.split("__")[1]
        up = os.path.join(run_dir, "uploads", _safe_part(tag))
        path = os.path.join(up, "merged", item_id + ".json")
        bases = [os.path.join(up, "input")]
    else:
        features = run["params"].get("features") or os.path.join(run_dir, "02_extract", "features")
        path = os.path.join(features, item_id.replace("/", "__") + ".json")
        bases = [
            b
            for b in (
                run["params"].get("data"),
                run["params"].get("features") and os.path.dirname(run["params"]["features"]),
            )
            if b
        ]
    if not os.path.isfile(path):
        return {}, bases
    with open(path, encoding="utf-8") as fh:
        return json.load(fh), bases


def _item_media(run_dir: str, run: dict, item_id: str) -> list[str]:
    """Image files of an item, resolved under the run's input folders and FTF_ALLOWED_ROOTS only."""
    rec, bases = _record(run_dir, run, item_id)
    out = []
    for rel in (rec.get("sources") or {}).get("media") or []:
        if not isinstance(rel, str) or os.path.splitext(rel)[1].lower() not in IMAGE_TYPES:
            continue
        for b in bases:
            base = os.path.realpath(b)
            real = os.path.realpath(os.path.join(base, rel))
            own = os.path.realpath(run_dir)
            if (
                real.startswith(base + os.sep)
                and os.path.isfile(real)
                and (real.startswith(own + os.sep) or _allowed(real))
                and _is_raster_image(real)
            ):
                out.append(real)
                break
    return out


def _is_raster_image(path: str) -> bool:
    """Served inline only if the bytes are a raster image (not by extension): never HTML or SVG
    renamed to .png, which could carry script."""
    from ftf.extractor import safety

    with open(path, "rb") as fh:
        kind, subtype = safety.sniff(fh.read(4096), os.path.basename(path), path)
    return kind == "image" and subtype in ("png", "jpeg", "gif", "webp")


@app.get(
    "/api/runs/{run_id}/media",
    tags=["results"],
    summary="One image of an item (screenshot or ad creative), for thumbnails; only from allowed folders",
)
def item_media(run_id: str, item: str, n: int = 0, w: int | None = None):
    """`w` (80..1600): a JPEG thumbnail of that width (never upscaled), cached in the run folder."""
    d = _run_dir(run_id)
    files = _item_media(d, _json(os.path.join(d, "run.json")), item)
    if not 0 <= n < len(files):
        raise HTTPException(404, "no such image")
    path, media_type = files[n], IMAGE_TYPES[os.path.splitext(files[n])[1].lower()]
    if w is not None:
        path, media_type = _thumbnail(d, path, max(80, min(int(w), 1600))), "image/jpeg"
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
            "Cache-Control": "private, max-age=3600",
        },
    )


def _thumbnail(run_dir: str, src: str, width: int) -> str:
    """JPEG (quality 80) of `src` scaled to `width` pixels, cached under <run>/_thumbs/ by content and width."""
    import hashlib

    from PIL import Image

    st = os.stat(src)
    key = hashlib.sha256(f"{src}|{st.st_mtime_ns}|{st.st_size}|{width}".encode()).hexdigest()[:24]
    out = os.path.join(run_dir, "_thumbs", f"{key}.jpg")
    if not os.path.exists(out):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with Image.open(src) as im:
            im = im.convert("RGB")
            if im.width > width:
                im = im.resize((width, max(1, round(im.height * width / im.width))), Image.Resampling.LANCZOS)
            tmp = out + ".tmp"
            im.save(tmp, "JPEG", quality=80, optimize=True)
            os.replace(tmp, out)
    return out


def _seen(rec: dict) -> tuple[str | None, str | None]:
    """First and last capture time from a record's timestamps (dates read by OCR are left out)."""
    import datetime as dt

    times = []
    for label, stamp in rec.get("timestamps") or []:
        if "ambiguous" in stamp or str(label).startswith("ocr."):
            continue
        try:
            t = dt.datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
        except ValueError:
            continue
        times.append(t if t.tzinfo else t.replace(tzinfo=dt.UTC))
    if not times:
        return None, None
    return min(times).isoformat(), max(times).isoformat()


def _evidence(run_id: str, run_dir: str, member_ids: list[str]) -> tuple[dict, dict]:
    """Per member: thumbnails and timeline; for the group: the overall timeline."""
    run = _json(os.path.join(run_dir, "run.json"))
    enrich = {}
    p = os.path.join(run_dir, "03_enrich", "corpus.json")
    if os.path.exists(p):
        enrich = _json(p)["items"]
    per = {}
    for m in member_ids:
        rec, _ = _record(run_dir, run, m)
        first, last = _seen(rec)
        n = len(_item_media(run_dir, run, m))
        per[m] = dict(
            first_seen=first,
            last_seen=last,
            registered=(enrich.get(m) or {}).get("registered"),
            media=[_media_url(run_id, m, i) for i in range(min(n, 6))],
        )

    def pick(key, f):
        return f([v[key] for v in per.values() if v[key]], default=None)

    timeline = dict(
        first_seen=pick("first_seen", min),
        last_seen=pick("last_seen", max),
        first_registered=pick("registered", min),
        last_registered=pick("registered", max),
    )
    return per, timeline


# ---------------------------------------------------------------- discovery (Meta Ad Library)

_discover_jobs: dict[str, dict] = {}


@app.post(
    "/api/discover",
    tags=["discovery"],
    status_code=202,
    summary="Search the Meta Ad Library for new ads (background); then start a run on its features",
)
def start_discover(req: DiscoverRequest) -> dict:
    jid = uuid.uuid4().hex[:8]
    log_dir = os.path.join(RUNS_DIR, "_discover")
    os.makedirs(log_dir, exist_ok=True)
    log = os.path.join(log_dir, f"{jid}.log")
    cmd = [
        sys.executable,
        "-m",
        "ftf.discover.run_once",
        "--country",
        req.country,
        "--days",
        str(req.days),
        "--max-total",
        str(req.max_total),
    ] + (["--no-video"] if req.no_video else [])
    for k in req.keywords:
        cmd += ["--keyword", k]
    if req.base_run:
        base = os.path.join(RUNS_DIR, os.path.basename(req.base_run), "02_extract", "features")
        if not os.path.isdir(base):
            raise HTTPException(404, f"run {req.base_run} has no extracted features")
        cmd += ["--base-features", base]
    with _lock:
        fh = open(log, "w", encoding="utf-8")  # noqa: SIM115  handle is the child's stdout; must outlive this request
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}  # progress lines reach the log as they happen
        proc = subprocess.Popen(cmd, cwd=HERE, stdout=fh, stderr=subprocess.STDOUT, env=env)
        _discover_jobs[jid] = dict(id=jid, pid=proc.pid, log=log, proc=proc, keywords=req.keywords)
    return {"id": jid, "poll": f"/api/discover/{jid}", "features": os.path.join(HERE, "data", "discover", "features")}


# ---------------------------------------------------------------- discovery rounds (history and results)

DISCOVER_ROOT = os.path.join(HERE, "data", "discover")
_ROUND = re.compile(r"^\d{8}T\d{6}Z$")


def _round_dir(round_id: str) -> str:
    if not _ROUND.match(round_id) or not os.path.isfile(os.path.join(DISCOVER_ROOT, round_id, "summary.json")):
        raise HTTPException(404, f"discovery round not found: {round_id}")
    return os.path.join(DISCOVER_ROOT, round_id)


def _round_ads(d: str) -> list[dict]:
    p = os.path.join(d, "ads.jsonl")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


@app.get(
    "/api/discover/rounds",
    tags=["discovery"],
    summary="Past discovery rounds (UI and scheduler), newest first, with what each one found",
)
def discover_rounds(limit: int = 30) -> list[dict]:
    if not os.path.isdir(DISCOVER_ROOT):
        return []
    out = []
    for name in sorted(os.listdir(DISCOVER_ROOT), reverse=True):
        if not _ROUND.match(name) or not os.path.isfile(os.path.join(DISCOVER_ROOT, name, "summary.json")):
            continue
        sm = _json(os.path.join(DISCOVER_ROOT, name, "summary.json"))
        queries = sm.get("keywords") or sorted(
            {a.get("query") for a in _round_ads(os.path.join(DISCOVER_ROOT, name)) if a.get("query")}
        )
        # "page:<id> (C-023)" are follow-up queries the round adds itself (all ads of a suspicious page)
        keywords = [q for q in queries if not q.startswith("page:")]
        out.append(
            dict(
                round=name,
                ads=sm.get("ads", 0),
                new_ads=sm.get("new_ads", 0),
                attached=len(sm.get("attached", [])),
                formed=len(sm.get("formed", [])),
                unlinked_new=sm.get("unlinked_new", 0),
                blocked=sm.get("blocked"),
                keywords=keywords,
                followed_pages=len(queries) - len(keywords),
            )
        )
        if len(out) >= limit:
            break
    return out


@app.get(
    "/api/discover/rounds/{round_id}",
    tags=["discovery"],
    summary="One discovery round: summary, campaigns joined or formed, and a card per ad found",
)
def discover_round(round_id: str) -> dict:
    """Each ad card: library link, advertiser page, text, dates, thumbnail, the campaign it is in
    (latest grouping of the discovery corpus) and its warning signals."""
    from ftf.explain import signals

    d = _round_dir(round_id)
    sm = _json(os.path.join(d, "summary.json"))
    level = sm.get("level", "campaign")
    graph_path = os.path.join(DISCOVER_ROOT, "out", "graph.json")
    groups = _json(graph_path)["levels"][level]["groups"] if os.path.exists(graph_path) else []
    group_of = {m: g for g in groups for m in g["members"]}
    feats = os.path.join(DISCOVER_ROOT, "features")
    cards = []
    for ad in _round_ads(d):
        iid = f"fb_{ad['ad_archive_id']}"
        rp = os.path.join(feats, iid + ".json")
        rec = _json(rp) if os.path.exists(rp) else {}
        g = group_of.get(iid)
        thumb = next(
            (
                f"/api/discover/media/{quote(m)}?w=320"
                for m in (rec.get("sources") or {}).get("media", [])
                if os.path.splitext(m)[1].lower() in IMAGE_TYPES
            ),
            None,
        )
        body = next((b for b in ad.get("body") or [] if b and len(b) > 20), "")
        cards.append(
            dict(
                id=iid,
                library_url=ad.get("library_url") or f"https://www.facebook.com/ads/library/?id={ad['ad_archive_id']}",
                page_name=ad.get("page_name"),
                page_id=ad.get("page_id"),
                page_likes=ad.get("page_like_count"),
                title=(ad.get("titles") or [None])[0],
                text=body[:400],
                display_domain=(ad.get("display_domains") or [None])[0],
                landing_url=(ad.get("landing_urls") or [None])[0],
                start=ad.get("start_date"),
                end=ad.get("end_date"),
                active=ad.get("is_active"),
                format=ad.get("display_format"),
                query=ad.get("query"),
                thumb=thumb,
                campaign=g
                and dict(
                    id=g["id"],
                    size=len(g["members"]),
                    confidence=g.get("confidence"),
                    materials=[m for m in g["members"] if not m.startswith("fb_")][:10],
                ),
                triage=rec.get("triage", []),
                signals=signals(rec.get("title", ""), rec.get("text", ""), rec.get("features")) if rec else None,
            )
        )
    # ads in a campaign first (largest first), then the rest
    cards.sort(key=lambda c: (c["campaign"] is None, -(c["campaign"] or {}).get("size", 0), c["id"]))
    return {**sm, "cards": cards}


@app.get("/api/discover/media/{path:path}", tags=["discovery"], summary="A downloaded ad creative (raster only)")
def discover_media(path: str, w: int | None = None):
    root = os.path.realpath(DISCOVER_ROOT)
    full = os.path.realpath(os.path.join(root, path))
    parts = os.path.relpath(full, root).split(os.sep)
    if not full.startswith(root + os.sep) or len(parts) != 3 or not _ROUND.match(parts[0]) or parts[1] != "media":
        raise HTTPException(404, "no such image")
    ext = os.path.splitext(full)[1].lower()
    if ext not in IMAGE_TYPES or not os.path.isfile(full) or not _is_raster_image(full):
        raise HTTPException(404, "no such image")
    media_type = IMAGE_TYPES[ext]
    if w is not None:
        full, media_type = _thumbnail(root, full, max(80, min(int(w), 1600))), "image/jpeg"
    return FileResponse(
        full,
        media_type=media_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
            "Cache-Control": "private, max-age=3600",
        },
    )


@app.get("/api/discover/{job_id}", tags=["discovery"], summary="Discovery job status and log tail")
def discover_status(job_id: str) -> dict:
    job = _discover_jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "job not found (jobs are kept in memory only)")
    code = job["proc"].poll()
    log = Path(job["log"]).read_text(encoding="utf-8", errors="replace")
    summary, stage, detail, round_id = None, "start", "", None
    for line in log.splitlines():
        if line.startswith("[run_once] round: "):
            round_id = line.split(": ", 1)[1].strip()
        elif line.startswith("[run_once] stage: "):
            stage, _, detail = line.split(": ", 1)[1].strip().partition(" ")
        elif line.startswith("[run_once] STOPPED"):
            stage, detail = "blocked", line.split(": ", 1)[1].strip()
        if line.startswith("[run_once] summary: "):
            path = line.split(": ", 1)[1].strip()
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    summary = json.load(fh)
    return {
        "id": job_id,
        "status": "running" if code is None else ("done" if code == 0 else "failed"),
        "exit_code": code,
        "keywords": job["keywords"],
        # search -> records -> grouping -> done (or blocked): for a progress bar instead of the log
        "stage": "done" if code == 0 and summary else stage,
        "stage_detail": detail,
        "round": round_id,
        "summary": summary,
        "log_tail": log[-4000:],
    }
