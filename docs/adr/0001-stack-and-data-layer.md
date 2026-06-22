# ADR 0001 — Stack and data layer

**Status:** Accepted · 2026-06-22

## Context

The AIA Engineer evaluation calls for a CPG sales-intelligence system covering
ingestion, transformation, analytics, forecasting, an LLM surface, an API, a
UI, and CI/CD. The team needs a Python-first stack that is realistic of a
Databricks medallion pattern but runnable locally on a laptop with no cloud
credentials.

## Decision

- **Language:** Python 3.11+, pinned dependencies, ruff for lint, pytest for
  tests.
- **Lakehouse:** DuckDB, with a **medallion** layout under `data/`:
  `raw/ → bronze/ → silver/ → gold/`. DuckDB plays the role Databricks plays
  in production.
- **Forecasting:** `scikit-learn` and `statsmodels` (seasonal-naive baseline
  plus an ML / stats challenger).
- **LLM:** Anthropic Claude API.
- **API:** FastAPI with Pydantic models.
- **UI:** Streamlit + Plotly.
- **Packaging / CI:** Docker image + GitHub Actions
  (install · lint · pytest · docker build on every push).

## Consequences

- Anyone can clone, `pip install`, and run the whole pipeline locally — no
  Spark cluster required.
- The medallion split is honoured even though storage is single-node DuckDB.
  Consumers only know table contracts, not the engine.
- Versions are pinned, so CI is reproducible. The cost is manual upgrades.
- Lint + tests + a docker build run on every push; a broken `requirements.txt`
  or a syntax error fails CI before merge.

## Extension points

- Swap DuckDB for Spark + Delta Lake without changing the consumer modules
  (`forecasting/`, `insights/`, `api/`, `ui/`). Only `ingestion/` and
  `transform/` need to learn the new engine.
- Push the Docker image to a registry and add a CD job; the choice of deploy
  target is intentionally deferred to a later ADR.
