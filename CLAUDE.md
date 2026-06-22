# CLAUDE.md — cpg-sales-intelligence

Project-scoped instructions for any Claude agent working in this folder. Read
this before making changes; keep it current.

## What this project is

A CPG sales-intelligence skeleton. A medallion lakehouse (bronze / silver / gold)
on DuckDB feeds two intelligence engines — a forecaster (numbers) and an LLM
(language) — surfaced through a FastAPI service and a Streamlit UI. DuckDB is a
local stand-in for Databricks; the architecture is designed so the storage
layer can later swap to Spark / Delta without changing the consumers.

## Folder layout — what goes where

```
code/                  Python source. `code/` IS the import root (see pyproject).
                       Note: there is intentionally NO `code/__init__.py` and
                       NO `code/tests/__init__.py` — `code` collides with the
                       stdlib `code` module if treated as a package, and
                       pytest collects tests by rootdir discovery instead.
  data_gen/            Synthetic CPG data generator. Produces files under data/raw/.
  ingestion/           Load raw files → bronze tables in DuckDB (typed, append-only).
  transform/           bronze → silver (conformed dims + facts) → gold (marts).
  forecasting/         Models that produce NUMBERS: revenue/demand forecasts by
                       category × region, with backtests (MAPE) and a
                       seasonal-naive baseline.
  insights/            LLM layer (Anthropic Claude): narrates gold + forecast
                       outputs and answers NL questions via *validated*
                       read-only text-to-SQL against gold marts.
  api/                 FastAPI. Routers (Pydantic-validated I/O) → services →
                       DuckDB (read-only on gold). Imports forecaster + insights.
  ui/                  Streamlit. Widgets collect filters, call the API, render.
                       **No business logic in UI.**
  tests/               pytest. One test module per code package, minimum.

data/                  Raw landings + the lakehouse DB.
  raw/                 Source CSVs from `code/data_gen/`. Subfolder
                       `.gitkeep` files are committed; CSV contents are
                       gitignored.
  warehouse.duckdb     SINGLE DuckDB file holding schemas bronze / silver /
                       gold (gitignored). The `bronze/`, `silver/`, `gold/`
                       sub-folders exist only as historical .gitkeep
                       placeholders — actual data lives in the DB file.
                       Populated by `code/ingestion/` (bronze) and
                       `code/transform/` (silver/gold, later).

docs/
  design/design-doc.md Architecture, data model, intelligence design, ops.
  adr/                 Architecture Decision Records (numbered).

logs/
  activity_log.md      HUMAN-OWNED. **Never edit, never append.** If it does not
                       exist, create it with only its header line once and stop.
  build_log.md         CLAUDE-OWNED. Append one entry per run: date, request,
                       files created/changed, test result, git commit hash.

.github/workflows/ci.yml    install → ruff lint → pytest → docker build on push.
Dockerfile                  Multi-purpose image; default CMD launches the API.
pyproject.toml              Packaging + pytest config + ruff config.
requirements.txt            Pinned runtime + dev dependencies.
```

## Hard rules

1. **`logs/activity_log.md` is human-owned.** Never edit or append to it in any
   run. Creating it once with only a header is the single exception, and only
   if it does not already exist.
2. **`logs/build_log.md` is Claude-owned.** Append after every meaningful run.
3. **The LLM never invents numbers.** Quantitative claims in narration must come
   from gold marts or the forecaster's output, not the model.
4. **No hardcoded predictions.** Forecasts come from `forecasting/` — not from
   strings or constants pasted into views, narration prompts, or tests.
5. **API/UI separation.** Streamlit holds no business logic. All computation
   happens behind FastAPI; UI calls the API.
6. **DuckDB is read-only on gold.** Writes only happen in `ingestion/` and
   `transform/`. API services must open DuckDB in read-only mode.
   **Bronze rule:** a 1:1 copy of source + load metadata. Schema drift may
   be reconciled (column renames); values must not be cleaned. All cleaning
   lives in silver. See ADR 0004.
7. **No silent secrets in code.** Use `python-dotenv` / env vars; `.env` is
   gitignored.

## Coding standards

- Python 3.11+. Type hints on public functions.
- Pinned dependencies in `requirements.txt`. If you add one, pin the version.
- One test module per code package. New module ⇒ new test module.
- Lint with `ruff check code` before commit; CI enforces it.
- Small commits with imperative subject lines (`feat:`, `chore:`, `docs:`, …).

## Keeping docs honest

- When a decision changes, update **both** `docs/design/design-doc.md` and the
  relevant ADR (or add a new ADR superseding the old one). Do not let code and
  docs drift.
- New cross-cutting decisions ⇒ new ADR file `docs/adr/NNNN-title.md`.

## When you finish a run

1. Append an entry to `logs/build_log.md`.
2. Verify the test suite is green.
3. Commit with a descriptive message.
4. Do **not** touch `logs/activity_log.md`.
