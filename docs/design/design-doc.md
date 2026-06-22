# Design Doc — cpg-sales-intelligence

**Status:** v0.1 (scaffold). Updated whenever an architectural decision changes.
**Owner:** CPG Sales Intelligence team.
**Companion records:** `docs/adr/0001-stack-and-data-layer.md`,
`docs/adr/0002-data-model.md`, `docs/adr/0003-intelligence-api-ui.md`.

## 1. Goal

Build a CPG sales-intelligence skeleton that, end-to-end, can:

1. Ingest two perspectives on sales — **sell-in** (invoices: us → retailer) and
   **sell-out** (POS: retailer → consumer, "third-party sold").
2. Conform them onto shared dimensions in a medallion lakehouse.
3. Produce **numbers** from a forecasting engine (revenue/demand by
   category × region, backtested, with a seasonal-naive baseline).
4. Produce **language** from an LLM that narrates gold marts + the forecast,
   and answers natural-language questions via validated read-only text-to-SQL.
5. Surface everything through a thin FastAPI service and a Streamlit UI that
   shows sell-in and sell-out **separately**, with a toggle, plus a gap view.

## 2. Architecture

```
                ┌────────────────┐
                │  data_gen      │  synthetic invoices + POS
                └──────┬─────────┘
                       ▼
                ┌────────────────┐
   data/raw ◄── │  files         │
                └──────┬─────────┘
                       ▼
                ┌────────────────┐
                │  ingestion     │  raw  → bronze (typed, append-only)
                └──────┬─────────┘
                       ▼
                ┌────────────────┐
                │  transform     │  bronze → silver (conformed dims + facts)
                │                │  silver → gold   (marts: by-geo, by-cat,
                │                │                   YoY, sell-in vs sell-out)
                └──────┬─────────┘
                       ▼
        ┌──────────────┴──────────────┐
        ▼                             ▼
 ┌─────────────┐               ┌─────────────┐
 │ forecasting │ numbers ────► │  insights   │  language (Claude narrates
 │ (sklearn /  │               │  (Anthropic │  gold + forecast; answers
 │  statsmodel)│               │   Claude)   │  NL via validated SQL)
 └──────┬──────┘               └──────┬──────┘
        └────────────┬────────────────┘
                     ▼
                ┌──────────┐
                │   api    │  FastAPI routers → services → DuckDB (RO on gold)
                └────┬─────┘
                     ▼
                ┌──────────┐
                │   ui     │  Streamlit. Widgets call API. No logic in UI.
                └──────────┘
```

**Storage:** DuckDB is the local stand-in for Databricks. The medallion split
(bronze / silver / gold) is honoured so that the storage layer can later swap
to Spark + Delta Lake without consumers (API, UI, forecaster, LLM) noticing.

**Boundaries:**

- Only `ingestion/` and `transform/` write to DuckDB. Everything downstream
  opens the database **read-only**.
- The LLM reads from gold + forecaster outputs; it does not synthesise numbers.
- Streamlit holds no business logic; it is a render layer over the API.

## 3. Data model

Two conformed facts on shared dimensions:

- `dim_product`  — sku, brand, category, sub-category, pack size.
- `dim_store`    — store id, retailer, region, geo (country/state/city).
- `dim_date`     — calendar with week / month / quarter / year, fiscal flags.
- `dim_customer` — retailer / chain hierarchy.

Facts:

- **`fact_sell_in`** — invoices (we → retailer). Line grain:
  `(invoice_id, line_no)`, with `customer_id`, `product_id`, `date_id`,
  `units`, `gross_revenue`, `discounts`, `net_revenue`.
- **`fact_sell_out`** — POS (retailer → consumer). Grain:
  `(store_id, product_id, week_date_id)`, with `units_sold`, `revenue`,
  `on_promo` flag.

Gold marts (views or materialised tables):

- `gold_fact_sales`        — unified long-format view tagging rows as `sell_in`
                             or `sell_out` for symmetric querying.
- `gold_sales_by_geo`      — sell-in & sell-out aggregated by region / period.
- `gold_sales_by_category` — sell-in & sell-out aggregated by category / period.
- `gold_sales_yoy`         — same-period prior-year comparison, both facts.
- `gold_sellin_vs_sellout` — gap view: shipped vs sold-through, with inventory
                             implication signal (depletion vs build-up).

## 4. Intelligence

Two engines, deliberately separated:

### 4.1 Forecaster — numbers

- Inputs: gold marts (primarily `gold_sales_by_category` joined to geo).
- Models: seasonal-naive **baseline** + an ML/stats challenger (e.g. ARIMA /
  Holt-Winters from `statsmodels`; gradient boosting from `scikit-learn`).
- Outputs: revenue / demand forecast by `(category, region, period)` with a
  point estimate and an interval.
- Evaluation: rolling-origin backtest reporting **MAPE** vs the baseline; the
  challenger must beat baseline to be promoted.
- Persistence: forecast results land in a small `forecast_*` table inside
  DuckDB so the API and the LLM can read them like any other gold mart.

### 4.2 LLM — language

- Provider: Anthropic Claude API.
- Two jobs:
  1. **Narrate** — given a gold slice + the relevant forecast, produce an
     executive summary. The slice and forecast values are passed in as
     structured context; the model must quote them, not invent them.
  2. **Answer NL questions** — text-to-SQL against gold marts. The generated
     SQL is **validated** before execution: read-only DuckDB session, SELECT
     only, allow-listed tables, statement parsed and rejected if it contains
     DDL/DML.
- Hard rule: the LLM never produces a number that does not appear in the
  context it was given or that the validated SQL did not return.

## 5. API (FastAPI)

- Routers (Pydantic-validated request + response models) →
  services (pure functions over DuckDB) → read-only connection to gold.
- The forecaster and insights modules are **imported**, not subprocesses.
- `/docs` is the auto-generated OpenAPI surface.
- Endpoint shape (sketch, not committed yet):
  - `GET /sales/by-geo?perspective=sell_in|sell_out&period=…`
  - `GET /sales/by-category?perspective=…&period=…`
  - `GET /sales/yoy?perspective=…&period=…`
  - `GET /sales/gap?period=…`
  - `POST /forecast` (category, region, horizon)
  - `POST /insights/narrate` (slice spec → text)
  - `POST /insights/ask` (NL question → text + the SQL it ran + the rows)

## 6. UI (Streamlit)

- Widgets collect filters (perspective toggle, period, geo, category).
- UI calls the API and renders. No DuckDB access, no model calls.
- A single page with two tabs: **Dashboard** (charts + narration) and
  **Ask** (NL question box; renders the SQL the model produced and the result).

## 7. Ops

- **Docker:** one image. Default `CMD` runs the API. Override `CMD` to launch
  the UI (`streamlit run code/ui/app.py`) or pipeline jobs.
- **Git:** the commit history is part of the deliverable; small, descriptive
  commits.
- **CI (GitHub Actions):** on every push — `pip install -r requirements.txt`,
  `ruff check code`, `pytest`, `docker build`.
- **CD:** intentionally left as an extension point. The image is built in CI
  but not pushed; a follow-up ADR will record the deploy target when chosen.

## 8. Extension points

- **Lakehouse:** swap DuckDB for Spark + Delta. Consumers only know the
  table contract.
- **Forecasting:** add per-SKU models, exogenous regressors (promo flag,
  weather), or a hierarchical reconciliation step.
- **LLM:** broaden text-to-SQL coverage, add tool-use for chart generation,
  or expose richer narration templates.
- **CD:** chosen target (Cloud Run / ECS / Fly / …) recorded in a future ADR.
