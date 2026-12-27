# Follow the Fake (ScamScan)

An explainable OSINT & threat-clustering system (branded **ScamScan** in the latest web UI) that links individual scam ads and fraudulent landing pages into coordinated campaigns using shared text, visual, DOM/HTML, code, and public infrastructure evidence. Built for **HackNation 2026** (NASK challenge *"Kolekcjoner fejków"*).

![Follow the Fake — campaign clustering overview across 4 linkage tiers on synthetic test corpus](docs/screenshot-campaigns.png)

---

## Concept

**The problem.** Online fraud campaigns rotate domains, ad copy, and landing pages constantly. Blocking a single reported URL only knocks out one leaf while dozens of clones operated by the same actor stay live. Analysts need a way to group incoming reports into campaigns — and to verify *why* two pages belong together (or why they were deliberately kept separate).

**The solution.** Follow the Fake extracts multi-modal signals from captured ads, landing pages, HAR/MHTML archives, screenshots, videos, and social-media reports, then builds a rarity-weighted **evidence graph** across four granularity tiers:

1. **Same page copies (`page`)** — duplicate ads or mirrors under new domains.
2. **Same campaign (`campaign`)** — shared campaign identifiers, offers, assets, or copy.
3. **Same operator (`operator`)** — shared tracking pixels, ad accounts, or owner fingerprints.
4. **Same tooling (`tooling`)** — shared phishing/scam kit templates and DOM/request structure.

Every edge carries rarity-weighted evidence (inspired by Fellegi-Sunter / Splink), conflicting identifiers trigger an explicit **veto**, weak bridges are cut (Tarjan bridges + Louvain community detection), and every cluster or non-link comes with a plain-language explanation.

![Follow the Fake — explainable campaign detail showing shared SHA-256 assets, images, headlines, and tracking pixels](docs/screenshot-evidence.png)

---

## Achieved Prototype

Follow the Fake runs **100% locally and offline with zero API keys required** (external enrichers like RDAP, `crt.sh`, CERT Polska warnings, Meta Ad Library discovery, and X mention intake are optional add-ons):

- **6-stage deterministic pipeline (`ftf/pipeline.py`):** Read-only ingestion of HTML, HAR, MHTML, images, OCR (Tesseract `pol`/`eng`), audio/video fingerprints (FFmpeg + Chromaprint), DOM skeletons, TLSH/ssdeep fuzzy hashes, tracking IDs, and URL parameters.
- **Explainable evidence graph & scoring (`ftf/graph.py`, `ftf/explain.py`, `config/relations.toml`):** Configurable 15-family default model (plus 43-family full model in `config/relations_full.toml`). Evaluated on the project's gold pair benchmark at **F1 0.94 (dev) / 0.96 (validation)** for campaigns and **0.97 / 0.99** for operators (see `docs/METHODOLOGY.md`).
- **New-material assessment (`ftf/assess.py` & `/api/runs/{id}/assign`):** Classifies incoming URLs or uploaded captures as `attach`, `ambiguous`, or `new` without ever opening untrusted URLs, and groups mutually linked new reports into candidate campaigns (`NEW-01`, ...).
- **FastAPI backend + built-in web UI + Streamlit demo:** Interactive campaign explorer, Cytoscape.js graph view, step-by-step run replay, evidence inspector, and Ad Library discovery view (`ftf/api.py`, `ftf/web/`, `app/streamlit_app.py`).
- **X (Twitter) mention-intake bot (`bot/xbot/` + `ftf/intake/xposts.py`):** Automated pipeline that collects posts where users tag the bot on X, deduplicates parent posts before paid API lookups, persists them to SQLite/Supabase, sends SMTP email alerts, and feeds collected posts directly into campaign clustering.
- **Verified offline test suite:** Core pytest suite (**195 passed, 8 skipped** on synthetic fixtures) and X-bot pytest suite (**58 passed**).

### Repository Layout

```text
ftf/
  pipeline.py         6-stage analysis runner (writes run.json + stage artifacts)
  api.py              FastAPI service + built-in web UI (/) + OpenAPI (/docs)
  web/                Built-in browser frontend (Campaigns, Graph, Assign, Ad Library, Run replay)
  extract.py          Multi-modal feature extraction (HTML, HAR, MHTML, OCR, images, video)
  generic.py          Kit-agnostic signals (DOM skeleton, request shape, TLSH, IDs)
  graph.py            Rarity-weighted evidence graph, conflict vetoes, Tarjan/Louvain clustering
  explain.py          Human-readable link / non-link / cut explanations
  assess.py           Single-command evaluation of new materials against an existing corpus
  intake/xposts.py    Bridge ingesting X-bot reports into feature records & clustering
  discover/           Optional Playwright-based Meta Ad Library collector
  storage/            SQLite / Postgres (Supabase) repository layer
bot/                  X (Twitter) mention-intake bot (xbot package, schema.sql, 6 test modules)
config/               Evidence families, weights, thresholds (relations.toml), background lists
app/                  Optional Streamlit demo client
docs/                 Methodology, data flow, clustering design, API spec, requirements matrix
eval/ & tests/        Benchmarks, ablation scripts, synthetic fixtures, automated tests
```

> **Privacy & safety by design:** Raw organizer datasets, runtime databases, and run outputs (`data/`, `runs/`, `out/`, `state/`) are excluded from git. All screenshots above use 100% synthetic `.example` fixtures. Capture directories are opened read-only and untrusted URLs are never executed or visited.

---

## Igor Komar's Contribution (Verifiable Git Evidence)

All contributions below are preserved in this repository's git history (author `misiolol`, GitHub `@0xKomar`):

| Commit | Date | Scope | Evidence & Impact |
|---|---|---|---|
| `97b043d` | 2026-11-21 | `main` | **`Add X bot that emails posts it gets tagged under`** — Designed and implemented the complete X mention-intake service (`bot/`, 20 files, +1,960 lines): X API v2 client (`bot/xbot/x_client.py`), mention collector with pre-lookup parent deduplication to minimize paid API calls (`bot/xbot/collector.py`), pluggable SQLite + Supabase persistence (`bot/xbot/storage.py`, `bot/schema.sql`), Gmail SMTP notification engine (`bot/xbot/notifier.py`), typed environment configuration (`bot/xbot/config.py`, `bot/.env.example`), CLI entrypoint (`bot/xbot/__main__.py`), scheduled runner workflow (`.github/workflows/x-bot.yml`), and comprehensive unit tests across 6 test files (`bot/tests/test_{collector,config,main,notifier,storage,x_client}.py`). |
| `00e7c9a` | 2026-11-21 | `main` | **`Remove the X bot README`** — Consolidated X-bot setup and bridge documentation into the main repository README. |

**Verified tests for Igor's module:** Running `pytest` inside `bot/` passes **58/58 tests** in ~0.13s offline.

---

## Run Locally

### Prerequisites

- **Python 3.11+** (tested on Python 3.13) and [**uv**](https://docs.astral.sh/uv/) (or standard `venv` + `pip`)
- Optional system tools for full media/OCR extraction (pipeline skips missing tools gracefully): `tesseract` (`pol`, `eng`), `ffmpeg`, `chromaprint` (`fpcalc`), `librsvg` (`rsvg-convert`)

### 1. Install

```bash
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -c requirements.lock -e ".[dev,demo]"
```

### 2. Run the Tests & Synthetic Pipeline

```bash
# Core test suite (synthetic fixtures, fully offline)
.venv/bin/python -m pytest -q

# X-bot test suite (fully offline)
(cd bot && ../.venv/bin/python -m pytest -q)

# Run the 6-stage pipeline on the built-in synthetic materials
.venv/bin/python -m ftf.pipeline --data tests/fixtures/materials --database none --no-video
```

### 3. Launch the API & Built-in Web UI

```bash
.venv/bin/uvicorn ftf.api:app --reload --port 8000
```

- Built-in web UI: `http://localhost:8000/`
- Interactive OpenAPI docs: `http://localhost:8000/docs`
- Optional Streamlit UI (in a second terminal):

```bash
FTF_API_URL=http://localhost:8000 .venv/bin/streamlit run app/streamlit_app.py
```

### 4. Docker (Optional)

```bash
docker compose build api
MATERIALS=/path/to/materials docker compose up -d api demo
```

For full methodology, ablation benchmarks, and evaluation details (in Polish), see [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md), [`docs/CLUSTERING.md`](docs/CLUSTERING.md), and [`docs/DATA_FLOW.md`](docs/DATA_FLOW.md).
