# Follow the Fake: notes for working in this repo

Vocabulary: `CONTEXT.md`. Pipeline: `docs/DATA_FLOW.md`. Method: `docs/METHODOLOGY.md`. Scoring: `config/relations.toml`.

## Data

- Organizer materials, downloaded datasets, crawler output, runs and the database stay out of git (`data/`, `runs/`, `out/`, `state/` are ignored). The challenge rules forbid redistributing the materials, and they hold third-party tokens and visitor IPs.
- Material folders are only read; nothing in them is executed or rendered.
- Tokens, sessions and visitor data are kept as hashes only.
- Landing pages linked from ads or posts are stored as URLs and never opened. The one exception is a URL a person pastes into `assign` with an explicit `fetch=true`: `ftf/capture.py` opens it once (public hosts only, no downloads). Nothing in the pipeline imports it (`tests/architecture/test_rules.py`).
- Keys stay in `.env`.

## Where code goes

| Package | Holds | Must not import |
|---|---|---|
| `ftf/models/` | Pydantic models (feature record, run, stage, material, campaign) | anything else from `ftf` |
| `ftf/storage/` | database access behind the `Store` interface | the engine |
| `ftf/graph.py`, `explain.py`, `results.py`, `generic.py` | scoring, grouping, explanations | storage, API, sources |
| `ftf/extract.py`, `ftf/extractor/` | files on disk → feature records | storage, API |
| `ftf/discover/`, `ftf/intake/`, `ftf/adapters/` | external sources → feature records | API |
| `ftf/pipeline.py` | runs the stages and wires the parts together | API |
| `ftf/api.py`, `ftf/web/` | HTTP and the demo page | — |

## Conventions

- Data crossing module boundaries is a model from `ftf/models/`; raw JSON is parsed into a model where it enters (files, X API, Supabase, HTTP).
- New evidence = a feature type produced by an extractor + a family in `config/relations.toml` + a Polish label in `config/labels_pl.toml`. The engine itself should not grow special cases.
- A change to scoring is kept only with numbers: `ftf.run eval` on the sample, `eval/external_check.py` on the external set, and the stress test; put before/after in the commit message.
- Tests use `tests/fixtures/` only (synthetic pages on `.example` domains). Run `.venv/bin/python -m pytest`; the X bot has its own tests in `bot/`.

## Database

- SQLite at `data/ftf.db` by default; Postgres/Supabase via `FTF_DATABASE_URL`.
- Schema changes go into both `ftf/storage/sql.py` and `ftf/storage/schema.sql`.
- Applying schema changes to the shared Supabase database is done by a person after review.
