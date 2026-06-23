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
- **`insights/`** — language only. **OpenAI API** (provider revised on
  2026-06-23 — see Revision note below). Two jobs: (a) **narrate** a gold
  slice + the relevant forecast, quoting structured context never inventing
  it; (b) **answer NL questions** by emitting SQL that is **validated**
  (SELECT-only, allow-listed tables, parsed-and-checked) and executed against
  a read-only DuckDB session. The key is read from `OPENAI_API_KEY` via the
  central `code/config.py` (loaded from `.env`); the key is never hardcoded
  and `.env` is gitignored.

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

## Revision — 2026-06-23

The LLM provider has been switched from **Anthropic Claude** (recorded in
ADR 0001) to **OpenAI**. Rationale: the upcoming `insights/` slice is being
implemented against OpenAI's text-to-SQL tooling. The intelligence/API/UI
contract recorded in this ADR is unchanged — the LLM still narrates over
gold + forecaster output, never invents numbers, and only emits validated
read-only SQL. Only the provider and the env-var name change. The key lives
in `OPENAI_API_KEY` (see `code/config.py` + `.env.example`).

ADR 0001's "LLM: Anthropic Claude API" entry stands as historical record;
the **current** decision is recorded here.

## Forecasting implementation note (2026-06-23)

The forecasting slice is now live (`code/forecasting/`). It implements
exactly the contract above:

- Inputs: `gold.sales_by_category` aggregated to `(metric_type, category,
  region, month)`.
- Models: seasonal-naive **baseline** + pooled `LinearRegression`
  **challenger**.
- Backtest: per-series holdout of the last 3 months with MAPE.
- Outputs: `gold.forecast(metric_type, category, region, forecast_month,
  predicted_revenue_usd, model, lower, upper)` and
  `gold.forecast_metrics(scope, model, mape)` — both refreshed every
  `python -m forecasting` run (idempotent drop + recreate).

### Per-series champion promotion rule (2026-06-23)

"Challenger must beat baseline to be promoted" is now applied **per
series**, not globally. For each real `(metric_type, category, region)`
series, the model with the lower backtest MAPE is promoted to champion;
its 6-month forecast lands in `gold.forecast_champion(metric_type,
category, region, forecast_month, predicted_revenue_usd, champion_model,
champion_mape, lower, upper)`. `gold.forecast_champion` is the **single
table** the API, dashboard, and LLM read as "the forecast" — both
underlying models stay in `gold.forecast` so the dashboard can show the
loser for comparison and the per-series MAPE is queryable from
`gold.forecast_metrics`.

The orphan-SKU `UNKNOWN` category from silver is intentionally
**excluded** from `gold.forecast_champion` — it is a data-quality bucket,
not a real category, so it must never be served as a real forecast.
Future excluded categories go in the `EXCLUDED_CATEGORIES` constant in
`code/forecasting/forecast.py`.

### Honest result

On this run the overall MAPEs are 18.68% (seasonal-naive) vs 68.07%
(LinReg). The pooled LinReg is **misspecified** for this data shape:
~24 monthly observations per series doesn't leave the global trend +
shared month/category/region dummies enough room to outperform a model
that just looks up the same-month value from a year ago.

But LinReg still wins **14 of the 50 real series** at the per-series
level (mostly sell_in series where the seasonal pattern is noisy enough
that a global pooled trend pays off). The champion-by-series rule then
lands the served-MAPE at **13.59%** — below both single-model averages
(15.09% naive, 29.25% LinReg over the same real series). That delta is
the value of per-series promotion: a single hardcoded model would leave
points on the table.

### Extension points (forecasting model side)

- Per-series **Holt-Winters** / **exponential smoothing** (statsmodels):
  cheap, handles the trend × seasonality multiplicatively, and is a
  natural next challenger.
- Per-series **ARIMA** (statsmodels): structurally more flexible than
  HW; handles autocorrelation explicitly.
- **Log-target** LinReg: the current LinReg is additive; a multiplicative
  trend × seasonality would benefit from `log1p(revenue)` regression.
- **Gradient boosting** with lag features (lightgbm / xgboost): can
  pool across series like the current LinReg but with non-linear
  interactions.
- Treat the champion-selection rule as the API contract: as more models
  land, they all write into `gold.forecast` with a new `model` value,
  and `gold.forecast_champion` re-derives without any consumer change.

## Extension points

- Add a tool-use layer to `insights/` so the model can request a chart or a
  specific aggregation explicitly, instead of generating SQL from scratch.
- Add per-SKU forecasts and hierarchical reconciliation in `forecasting/`.
- Expose the API behind a CDN / auth layer; the current scaffold leaves auth
  to a follow-up ADR.
- Replace Streamlit with a richer SPA if/when the UI complexity warrants it.
