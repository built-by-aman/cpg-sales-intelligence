# ADR 0003 — Intelligence split, API and UI construction

**Status:** Accepted · 2026-06-22

## Context

"Intelligence" in a CPG analytics product means two different things:

1. Producing **numbers** the business does not yet have — forecasts, anomaly
   scores, lift estimates.
2. Producing **language** the business does not have time to write — narration,
   answers to ad-hoc questions, executive summaries.

Conflating them by asking an LLM to "predict revenue" is the most common
failure mode in this space: the model is confident, fluent, and wrong. We need
to draw the line up front.

## Decision

### Two engines, deliberately separated

- **`forecasting/`** — numbers only. `scikit-learn` and `statsmodels`. Outputs
  point + interval forecasts by `(category, region, period)`. Evaluated with a
  rolling-origin backtest (MAPE) against a seasonal-naive baseline; the
  challenger must beat baseline to be promoted. Forecast results are written
  to a `forecast_*` table in DuckDB so they look like any other gold mart.
- **`insights/`** — language only. Anthropic Claude. Two jobs: (a) **narrate**
  a gold slice + the relevant forecast, quoting structured context never
  inventing it; (b) **answer NL questions** by emitting SQL that is
  **validated** (SELECT-only, allow-listed tables, parsed-and-checked) and
  executed against a read-only DuckDB session.

**Hard rule:** the LLM never emits a number that did not arrive in its
context or come back from the validated SQL it ran.

### API — thin FastAPI

- Routers (Pydantic-validated I/O) → services (pure functions) →
  read-only DuckDB on gold.
- The forecaster and insights modules are imported, not subprocesses.
- `/docs` is the OpenAPI surface; that is the spec.

### UI — thin Streamlit

- Widgets collect filters → call the API → render with Plotly.
- **No business logic in the UI.** No direct DuckDB access. No model calls.
- One page, two tabs: Dashboard (charts + narration) and Ask (NL question →
  rendered SQL + result table + answer).

## Consequences

- Forecast quality is testable in isolation (backtest in CI eventually) and
  cannot be papered over by a fluent narrator.
- The LLM's failure modes shrink: it cannot hallucinate revenue figures
  because it never produces a figure it was not handed.
- The API surface is small and documented for free. The UI is replaceable
  without touching any logic — useful if a stakeholder demands a different
  front end.

## Extension points

- Add a tool-use layer to `insights/` so the model can request a chart or a
  specific aggregation explicitly, instead of generating SQL from scratch.
- Add per-SKU forecasts and hierarchical reconciliation in `forecasting/`.
- Expose the API behind a CDN / auth layer; the current scaffold leaves auth
  to a follow-up ADR.
- Replace Streamlit with a richer SPA if/when the UI complexity warrants it.
