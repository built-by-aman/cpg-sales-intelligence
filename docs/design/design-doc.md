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
 │ forecasting │ numbers ────► │  insights   │  language (OpenAI narrates
 │ (sklearn /  │               │  (OpenAI    │  gold + forecast; answers
 │  statsmodel)│               │   API)      │  NL via validated SQL)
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

- Provider: **OpenAI API** (revised from Anthropic Claude on 2026-06-23 —
  see ADR 0003). Key read from `OPENAI_API_KEY` via the central
  `code/config.py` (loaded from `.env`); never hardcoded.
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

## 7. Synthetic data generator (`code/data_gen`)

The pipeline runs end-to-end against synthetic data. The generator writes the
dimensions and BOTH facts to `data/raw/` as CSVs:

| File                    | Grain                          | Notes                              |
|-------------------------|--------------------------------|------------------------------------|
| `product_master.csv`    | sku                            | 20 SKUs across 5 categories        |
| `customer_master.csv`   | customer_id                    | 14 customers, 4 customer_types     |
| `store_region.csv`      | store_id                       | 60 stores; **dirty state strings** |
| `region_ref.csv`        | state                          | CLEAN state→region lookup          |
| `promo_calendar.csv`    | (target, region, window)       | 30 promo windows                   |
| `invoices_pos_a.csv`    | invoice line                   | sell-in, main file, canonical cols |
| `invoices_pos_b.csv`    | invoice line                   | sell-in subset, **drifted cols**   |
| `pos_sellout.csv`       | store × sku × week (Mondays)   | sell-out                           |

Both facts are driven by the same underlying demand:

```
demand = base_per_sku × monthly_seasonality(category) × region_popularity
         × yearly_trend(1.08^years) × promo_lift × customer_type_weight × noise
```

Sell-out is derived from that same demand at weekly cadence, then shaped into
a consumer-sales signal:

1. **Per-store inventory lag** of 1–3 weeks (the time it takes for an invoice
   to land at a retailer and become available on shelves).
2. **Trailing 3-week moving average** smoothing — consumer demand is steadier
   than the lumpy weekly shipment cadence.
3. **Modest weekly lognormal noise** (σ = 0.25) on top of the smoothed series.
4. **Global scale** so cumulative POS lands at
   `target_ratio × cumulative NET sell-in` over the 24-month window, with
   `target_ratio` drawn deterministically from `[0.95, 1.00]`.

The result: units approximately conserve at window level, but **weekly**
sell-out vs sell-in fluctuates above and below 1.0 as channel inventory
builds up after each shipment and depletes through consumer demand. That
weekly fluctuation — not a flat coverage factor — is the channel-inventory
signal `gold_sellin_vs_sellout` is meant to surface.

Quality issues are baked in deliberately so the transform layer has something
to clean: ~5% null `unit_price`, ~3% null/zero `quantity`, mixed date formats
(ISO / `MM/DD/YYYY` / `DD/MM/YYYY` / `DD.MM.YYYY`), ~2% duplicate invoice
lines, ~2-4% returns (negative quantity), dual currency (USD majority + EUR
subset routed entirely to `invoices_pos_b.csv`), inconsistent state strings in
`store_region.csv` (`CA` / `California` / `calif.`), and a handful of orphan
SKUs (`GHOST-001..003`) absent from `product_master.csv`.

Determinism is enforced by a single seeded `np.random.default_rng` threaded
through every step. `python -m data_gen` (or `data_gen.generate_all()`) is
the entry point.

## 8. Bronze ingestion (`code/ingestion`)

The lakehouse is a **single DuckDB file** — `data/warehouse.duckdb` (gitignored)
— with three schemas: `bronze`, `silver`, `gold`. This is the local stand-in
for a managed lakehouse; consumers (forecasting, insights, api, ui) only know
the table contract, so the storage layer can be swapped later. ADR 0004
records the rationale.

**Bronze rule (strict):** a faithful 1:1 copy of source plus load metadata.
Schema drift is reconciled (pos_b's renamed columns are mapped onto canonical
names) but **values are not cleaned**. Nulls, duplicates, mixed date formats,
dual currency, and orphan SKUs all survive verbatim. Cleaning happens in silver.

Tables created:

| Table                    | Source                                            |
|--------------------------|---------------------------------------------------|
| `bronze.product_master`  | `product_master.csv`                              |
| `bronze.customer_master` | `customer_master.csv`                             |
| `bronze.store_region`    | `store_region.csv`                                |
| `bronze.region_ref`      | `region_ref.csv`                                  |
| `bronze.promo_calendar`  | `promo_calendar.csv`                              |
| `bronze.pos_sellout`     | `pos_sellout.csv`                                 |
| `bronze.invoices`        | `invoices_pos_a.csv ∪ invoices_pos_b.csv`         |

Every bronze table carries three metadata columns:

- `_source_file`    — the source CSV's basename. For `bronze.invoices` this
                      distinguishes pos_a rows from pos_b rows.
- `_loaded_at`      — DuckDB `CURRENT_TIMESTAMP` at the moment of load.
- `_ingest_run_id`  — UUID4 issued once per `build_bronze()` call; the same id
                      stamps every row loaded in that run.

CSVs are read with DuckDB's `read_csv_auto(path, all_varchar=True)` so every
column is loaded as VARCHAR and messy values survive intact (empty CSV cells
still become SQL `NULL` via DuckDB's default `nullstr=""`). The build is
**idempotent**: each call drops and recreates the `bronze` schema, so a rerun
on the same raw inputs is deterministic at row-count level.

Schema-drift mapping for `bronze.invoices`:

```
pos_b column  →  canonical column
inv_no        →  invoice_id
date          →  invoice_date
cust_id       →  customer_id
store         →  store_id
item_sku      →  sku
qty           →  quantity
price         →  unit_price
curr          →  currency
channel       →  channel
```

Entry points: `from ingestion import build_bronze` or `python -m ingestion`
(both default to `data/warehouse.duckdb` and `data/raw/`).

## 9. Silver transform (`code/transform`)

Silver is the cleaning layer. It takes bronze (raw VARCHAR with every dirty
value intact) and produces typed, conformed, deduplicated, **non-destructive**
facts and dims plus an audit table for every dropped row.

`build_silver()` is idempotent — it drops and recreates the silver schema on
every call.

### Tables

| Table                   | Purpose                                                   |
|-------------------------|-----------------------------------------------------------|
| `silver.dim_product`    | typed; includes an `UNKNOWN` member with `list_price = AVG` so orphan-SKU facts can still join and be priced |
| `silver.dim_customer`   | typed; name casing standardised (title case)              |
| `silver.dim_store`      | typed; state canonicalised against `bronze.region_ref`    |
| `silver.dim_date`       | calendar over the union of fact date ranges               |
| `silver.fact_sell_in`   | cleaned invoice lines                                     |
| `silver.fact_sell_out`  | cleaned POS rows                                          |
| `silver.rejects`        | audit table: rejected row + reason + source               |

### `fact_sell_in` pipeline (in order)

1. **Dedup** — partition by all canonical columns; keep the first
   `_loaded_at` per partition; the extras land in `silver.rejects` with
   `reject_reason = 'duplicate'`.
2. **Date parse** — try `%Y-%m-%d`, then `%d.%m.%Y`, then `%m/%d/%Y`, then
   `%d/%m/%Y`. For ambiguous slash dates, the parse landing inside the
   24-month window wins; if both interpretations land in-window, US default
   (`%m/%d/%Y`) wins; if neither parses at all, the row is rejected with
   `reject_reason = 'unparseable_date'`.
3. **Quantity** — null or zero quantity rows are rejected with reason
   `null_quantity` / `zero_quantity`. **Quantities are never zero-filled** —
   silent fixes would mask real source-system bugs.
4. **Price imputation** — null `unit_price` rows are imputed from
   `dim_product.list_price` (orphan SKUs land on the UNKNOWN row's
   AVG-derived list price). `price_imputed = true` records the imputation.
5. **Currency normalisation** — `unit_price_usd = unit_price × FX[currency]`,
   using a single time-invariant rate (`EUR→USD = 1.0870`). `currency_orig`
   is kept. The rate is a deliberate simplification — see *Extension points*.
6. **Orphan SKUs** — SKUs absent from `bronze.product_master` are mapped to
   the UNKNOWN member of `dim_product`; `sku_unknown = true`.
7. **Returns** — rows with `quantity < 0` are kept with `is_return = true`;
   `revenue_usd` for these is naturally negative.
8. **Quality flags** — a `quality_flags` VARCHAR concatenates the true flag
   names (e.g. `'price_imputed,is_return'`) for convenience.

### `fact_sell_out` pipeline

Lighter: dedup → reject rows with NULL `units_sold` → type-cast → compute
`retail_price_usd` and `sellout_revenue_usd` via the same FX constant.

### Reconciliation

```
bronze.invoices  == silver.fact_sell_in  + silver.rejects WHERE _source_table = 'bronze.invoices'
bronze.pos_sellout == silver.fact_sell_out + silver.rejects WHERE _source_table = 'bronze.pos_sellout'
```

Tests assert both equalities exactly.

### FX is a simplification

The single time-invariant `EUR → USD = 1.0870` is the cleanest possible
silver-layer policy: every row gets a USD figure with one well-known rule.
Real FX fluctuates daily, and a future ADR may introduce a
`silver.dim_fx_daily` table joined on `invoice_date` for proper history. The
seam exists: today the FX value lives in `SilverConfig.fx_eur_to_usd`; a
daily-rate version replaces that single multiplier with a date-keyed join.

## 10. Gold marts (`code/transform/gold.py`)

Gold is the business-ready layer. Five marts the API and dashboard query
directly. All built by joining silver to its dims — no further cleaning,
no new business logic. Returns flow through naturally (negative
`revenue_usd` in sell-in), so monthly / yearly aggregates are NET.

`build_gold()` is idempotent — drops and recreates the gold schema each call.

| Mart                     | Grain                                          | Use case                                |
|--------------------------|------------------------------------------------|-----------------------------------------|
| `gold.fact_sales`        | invoice line (denormalised)                    | ad-hoc drill-down for the LLM and BI    |
| `gold.sales_by_geo`      | metric_type × region × state × year × month    | maps + state-level reporting            |
| `gold.sales_by_category` | metric_type × category × sub_cat × region × month | category mix + share-of-shelf       |
| `gold.sales_yoy`         | metric_type × state × year                     | YoY headline                            |
| `gold.sellin_vs_sellout` | region × year × month                          | channel inventory build-up / depletion  |

**`metric_type` axis.** `sales_by_geo` and `sales_by_category` carry both
sell-in and sell-out under a single `metric_type ∈ {sell_in, sell_out}`
column rather than as separate marts. The dashboard's perspective toggle
just rewrites a SQL filter — same shape on both sides.

**YoY semantics.** `prior_year_revenue_usd` is the same `(metric_type,
state)` annual revenue lagged by one year; `yoy_pct` is the **ratio**
`(current - prior) / prior`. Both NULL for the earliest year on record.

**`sellin_vs_sellout`.** `gap_units = sell_in_units - sell_out_units` and
`ratio = sell_out_units / sell_in_units`. The cumulative ratio sits in
[0.85, 1.05] (units conserve over the window — channel inventory cannot
build forever) while monthly ratios swing above and below 1.0 (the
inventory-timing signal).

**Reconciliation contract.** Gold rolls up silver — no new numbers are
invented. Tests assert exact equality of revenue + unit totals between
silver facts and the corresponding `metric_type` slice of the gold marts.

## 11. Forecasting (`code/forecasting`)

The first half of §4 — **numbers** — is now implemented.

**Inputs.** A monthly panel is built from `gold.sales_by_category`,
aggregated to `(metric_type, category, region, year, month)`. ~55 series ×
~24 months ≈ 1,200 observations.

**Models.**

1. **Seasonal-naive baseline.** `pred(M) = actual(M − 12)`. Falls back to
   the series' last observed value when no 12-month lookback exists. No
   features, no parameters, no training time. The bar everything else has
   to clear.

2. **Pooled linear regression** (the challenger, scikit-learn
   `LinearRegression`). **One** model trained across **all** series.
   Features per `(series, month)`:
   - `t` — shared time index across series (months from the panel's
     earliest observation). Gives the model a global trend.
   - month-of-year one-hot (11 dummies). Additive seasonality.
   - `category`, `region`, `metric_type` one-hot. Series-level intercepts.

   Pooling matters because each individual series only has ~24 monthly
   observations — too few to fit a per-series model reliably. Sharing the
   trend and seasonality coefficients across series lets the model learn
   from the whole panel; the per-series dummies give it room to shift.

**Backtest.** Per-series holdout of the last 3 months (a global cutoff
would silently exclude any series that ends earlier — relevant for the
small UNKNOWN-category panel). MAPE is computed per series and overall.
Both models' overall MAPE lands in `gold.forecast_metrics(scope='overall')`;
per-series MAPE lands as `scope = 'metric_type|category|region'` rows.

**Forecast.** Both models are then refit on the full panel and project the
next 6 months per series. Outputs land in `gold.forecast` with `lower /
upper` bands derived as `pred × (1 ± per-series MAPE)`, lower-clipped to 0.

**Hard rules.**

- Forecasts are **learned from gold**. No hardcoded predictions, anywhere.
- The seed (`RANDOM_SEED = 20260623`) is fixed; the test suite asserts two
  independent runs produce byte-identical `gold.forecast` rows.
- `build_forecast()` is idempotent — drops + recreates `gold.forecast` and
  `gold.forecast_metrics` each call.

**Entry points.** `from forecasting import build_forecast` or
`python -m forecasting`. Default DB is `code/config.py`'s
`CONFIG.db_path = data/warehouse.duckdb`.

**Current MAPE (this run).** seasonal-naive ≈ 19%, linreg ≈ 68% — the
baseline beats the challenger **overall**. The pooled LinReg is
misspecified for this data shape (~24 monthly obs/series), but LinReg
still wins 14 of the 50 real series at the per-series level.

**Per-series champion promotion** (the "challenger must beat baseline"
rule applied per series, not globally). For every real
`(metric_type, category, region)` series the model with the lower
backtest MAPE is promoted; its 6-month projection lands in
**`gold.forecast_champion`**:

```
metric_type | category | region | forecast_month | predicted_revenue_usd
                                                 | champion_model | champion_mape
                                                 | lower | upper
```

`gold.forecast_champion` is the **single table** the API, dashboard,
and LLM read as "the forecast". Both underlying models stay in
`gold.forecast` so the dashboard can show the loser for comparison.

The orphan-SKU `UNKNOWN` category from silver is intentionally
**excluded** from `gold.forecast_champion` (it's a data-quality bucket,
not a real category). Excluded categories live in
`EXCLUDED_CATEGORIES` in `code/forecasting/forecast.py`.

**Served MAPE today.** Champion-by-series lands at **13.59%** — below
both single-model averages over the same real series (15.09% naive,
29.25% LinReg). The delta is the value of per-series promotion: a
single hardcoded model would leave points on the table.

## 12. Insights (`code/insights`) — LLM narration + text-to-SQL

The second half of §4 — **language** — is now implemented. The slice is
a **library** that the upcoming FastAPI service will call directly; a
small CLI (`python -m insights summarize / ask "…"`) exercises both
entry points for manual or live testing.

**Two functions, both with the same hard rule: the LLM never invents
numbers.**

### `summarize_trends(filters)`

1. Compute the numeric context deterministically in SQL over gold:
   - `yoy_by_metric` — annual revenue + prior-year revenue per
     metric_type, region-filtered.
   - `top_movers_up` / `top_movers_down` — top 3 and bottom 3
     (category, region) by YoY pct in the latest complete year.
   - `forecast_direction` — average `gold.forecast_champion` prediction
     vs the average of the last 3 actual months, per metric_type.
2. Send the resulting JSON to the LLM with a strict system prompt:
   "use ONLY the numbers in this block — do not introduce any figure
   that does not appear here, do not compute new statistics."
3. Return `{'prose', 'numbers_used'}` so the dashboard / API can show
   both the narration AND the deterministic numbers it was built from.

### `answer_question(question)` — text-to-SQL

1. Pull the live gold schema from `information_schema.columns` and
   build a compact schema description.
2. Ask the LLM for ONE read-only SELECT.
3. Run the candidate through `sql_guard.validate_sql`:
   - single statement,
   - SELECT-only (sqlglot, DuckDB dialect),
   - no forbidden keywords (`INSERT, UPDATE, DELETE, DROP, ALTER,
     CREATE, ATTACH, DETACH, COPY, PRAGMA, SET, TRUNCATE, GRANT,
     REVOKE, EXECUTE, VACUUM, REPLACE`),
   - every table reference in `gold.*` (CTEs allowed),
   - auto-`LIMIT 1000` when absent.
4. On reject: return `rows=[]` + a polite explanation in `answer`,
   carry `guard_reason` for the API.
5. On accept: execute on a **read-only** DuckDB connection, then pass
   the rows back to the LLM with a second prompt — "phrase the answer
   using ONLY these numbers".
6. Return `{'generated_sql', 'rows', 'answer', 'guard_reason'}`.

### Test strategy

Both entry points take `chat_fn=...` so tests inject a stub. CI runs
116 tests with zero live API calls and never needs a key. A separate
manual path (`python -m insights …`) exercises the live OpenAI client
when `OPENAI_API_KEY` is present in `.env` — gated by key existence,
never auto-run.

`get_client()` reads the key on every call so test fixtures can
`monkeypatch.delenv("OPENAI_API_KEY")` between tests and assert the
friendly `RuntimeError` (no traceback from inside the OpenAI SDK).

## 13. API (`code/api`, FastAPI)

The API is **thin**: routers parse query params, services do the read,
Pydantic shapes the response. No business logic in any route. The
forecaster and insights modules are **imported**, not subprocesses.

### Endpoints

| Method | Path                    | Purpose                                                |
|--------|-------------------------|--------------------------------------------------------|
| GET    | `/health`               | liveness probe                                         |
| GET    | `/sales/by-geo`         | `gold.sales_by_geo` rows (filterable)                  |
| GET    | `/sales/by-category`    | `gold.sales_by_category` rows                          |
| GET    | `/sales/yoy`            | `gold.sales_yoy` rows                                  |
| GET    | `/sales/gap`            | `gold.sellin_vs_sellout` rows                          |
| GET    | `/forecast`             | `gold.forecast_champion` (champion per series)         |
| POST   | `/insights/narrate`     | `summarize_trends(filters)` → `{prose, numbers_used}`  |
| POST   | `/insights/ask`         | `answer_question(question)` → `{generated_sql, rows, answer, guard_reason}` |

All `/sales/*` and `/forecast` queries use `(CAST(? AS …) IS NULL OR col = ?)`
parameterised WHERE clauses — values are never interpolated into the SQL
string. Every DuckDB connection opens `read_only=True` and is closed in a
`finally`.

### Dependency injection seams (`code/api/deps.py`)

- `get_db_path()` — the warehouse location. Tests override with
  `app.dependency_overrides[get_db_path] = lambda: tmp_db`.
- `get_chat_fn()` — the LLM `chat()` function. Tests override with a
  stub closure. CI never makes a network call.

This is why FastAPI was the right framework choice over a homegrown
HTTP wrapper: `app.dependency_overrides` gives us per-test seams without
monkeypatching module globals.

### CORS

`CORSMiddleware` allows `*` origins for the Streamlit UI (and local
development). Production deployments should tighten `allow_origins` to
the actual UI host.

### Boot

```
uvicorn api.app:app --host 0.0.0.0 --port 8000
# or, equivalently:
python -m api --host 0.0.0.0 --port 8000
```

`/docs` renders the auto-generated Swagger UI; `/openapi.json` is the
machine-readable spec.

## 14. UI (`code/ui`, Streamlit)

The UI is a **thin HTTP client** — every figure on screen comes from the
API. No DuckDB access, no LLM calls, no business logic in this process.
`API_BASE_URL` is read from the environment (default
`http://localhost:8000`) so the same artefact runs locally, in
docker-compose, and against any deployed API.

### Views (all driven by a shared sidebar filter bar)

| Tab                       | Endpoint(s)                                           |
|---------------------------|-------------------------------------------------------|
| Geo                       | `GET /sales/by-geo`                                   |
| Category                  | `GET /sales/by-category`                              |
| Trend + Forecast          | `GET /sales/by-category` + `GET /forecast` (champion) |
| Sell-in vs Sell-out       | `GET /sales/gap`                                      |
| Narrate                   | `POST /insights/narrate`                              |
| Ask                       | `POST /insights/ask`                                  |

The shared sidebar carries `metric_type` (radio: `sell_in` / `sell_out`),
`region`, `state`, `category`, `year`. Every view picks only the filter
keys its endpoint accepts (`_filters_for(view_filters, sidebar_filters)`)
and re-renders on any sidebar change — Streamlit's standard rerun cycle.

### Trend + Forecast view

History pulled from `/sales/by-category`, monthly totals aggregated over
sub-categories and regions matching the filter. Forecast pulled from
`/forecast` for the same `(metric_type, category, region)` slice — the
champion rows only — and concatenated onto the history line with a
`line_dash="series"` switch at the boundary so the eye picks up "this is
predicted, not actual."

A **same-months YoY** sub-chart compares the latest year's available
months (e.g. Jan–May 2026) against the same months of the prior year.
This avoids the "2026 looks down 60%" trap caused by 2026 being a
partial calendar year in our data.

### Ask box (text-to-SQL)

Free-text question → `POST /insights/ask`. Renders:
1. The phrased answer.
2. If `guard_reason` is populated, a yellow warning instead of rows.
3. Otherwise the returned `rows` as a `st.dataframe`.
4. The `generated_sql` inside an expander, always — transparency
   regardless of accept/reject.

### Graceful API-down handling

The app calls `/health` at startup. If the API is unreachable, the UI
shows a friendly error pointing at the missing service and `st.stop()`s
— no stack trace, no half-rendered widgets.

### Test strategy

The UI is verified entirely in CI **without** a running API or a live
Streamlit server. `code/tests/test_ui.py` mocks `requests.get` and
`requests.post`, then asserts that every wrapper:
- hits the right URL with the right query params,
- strips `None`-valued filters,
- raises `APIError` on network / non-2xx,
- view helpers (`_filters_for`, `_rows_or_empty`) shape data correctly.

A render-smoke import test catches syntax / import-graph regressions
in `views.py` and `app.py`. Streamlit's `AppTest` API is available if
the UI grows enough that import smoke is insufficient.

### Boot

```
# terminal A
uvicorn api.app:app --host 0.0.0.0 --port 8000

# terminal B
streamlit run code/ui/app.py
```

A future docker-compose file (Extension point) wraps both behind one
`docker compose up`.

## 15. Ops

- **Docker:** one image. Default `CMD` runs the API. Override `CMD` to launch
  the UI (`streamlit run code/ui/app.py`) or pipeline jobs.
- **Git:** the commit history is part of the deliverable; small, descriptive
  commits.
- **CI (GitHub Actions):** on every push — `pip install -r requirements.txt`,
  `ruff check code`, `pytest`, `docker build`.
- **CD:** intentionally left as an extension point. The image is built in CI
  but not pushed; a follow-up ADR will record the deploy target when chosen.

## 16. Extension points

- **Lakehouse:** swap DuckDB for Spark + Delta. Consumers only know the
  table contract.
- **Forecasting:** add per-SKU models, exogenous regressors (promo flag,
  weather), or a hierarchical reconciliation step.
- **LLM:** broaden text-to-SQL coverage, add tool-use for chart generation,
  or expose richer narration templates.
- **CD:** chosen target (Cloud Run / ECS / Fly / …) recorded in a future ADR.
