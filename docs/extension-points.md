# Extension points

A consolidated map of every "this is deliberately the simple-now choice,
the seam for later is X" decision in the codebase. Each item points at
the file that owns the rule and (where applicable) the ADR / design-doc
section that records the original decision.

The intent is that a future engineer can scan this one page, pick the
extension that matches their constraint, and find both the code seam and
the why.

---

## 1. Storage engine: DuckDB → Spark / Databricks (or Iceberg)

**Today:** a single DuckDB file `data/warehouse.duckdb` with three
schemas (`bronze`, `silver`, `gold`). All readers open it `read_only=True`.

**Why it's the right starting point:** zero-ops, sub-second analytics on
the local box, one artefact to ship. The medallion split is already
honoured so the storage layer is the only thing that needs to change.

**Seam:** `code/ingestion/bronze.py::build_bronze`,
`code/transform/silver.py::build_silver`, `code/transform/gold.py::build_gold`,
`code/forecasting/forecast.py::build_forecast`, and the read-only
`duckdb.connect(..., read_only=True)` calls in `code/api/db.py` and
`code/insights/insights.py`.

**Future:** replace `duckdb.connect(...)` with a Spark session (or a
Databricks workspace handle). The schema contracts — table names,
column names, row grain — are exactly the inputs to that swap. Bronze
"all VARCHAR + load metadata" maps cleanly to a Delta / Iceberg bronze
table; the silver / gold SQL is mostly portable (the COALESCE date-parse
and the `try_strptime` calls are the two DuckDB-specific bits).

**Recorded in:** ADR 0001 (stack), ADR 0004 (one-file warehouse).

---

## 2. Data sources: synthetic `data_gen` → real POS / S3 / API feeds

**Today:** `code/data_gen/` writes 5 dim CSVs + two invoice CSVs (one
schema-drifted) + one POS CSV into `data/raw/`. Deterministic, seeded,
~125 k POS rows in a few seconds.

**Seam:** anything that drops the same column shape into `data/raw/`
flows through unchanged. `bronze.invoices` already unions two source
files with different column names; adding a third feed is one more
SELECT branch in `code/ingestion/bronze.py`.

**Future:**
- **POS:** a daily S3 sync to `data/raw/pos/YYYY-MM-DD.csv.gz` plus a
  glob in the ingestion query. Add `_source_file` parsing for the date.
- **Invoices:** a SFTP or EDI listener writing to `data/raw/invoices/`.
- **Real distributor exports** (multiple drifted schemas): grow the
  `POS_B_TO_CANONICAL` map in `code/ingestion/bronze.py` into a
  per-source dispatch dict.

---

## 3. FX: static constant → time-varying daily rates

**Today:** `EUR → USD = 1.0870` (a single config knob,
`SilverConfig.fx_eur_to_usd`). Applied uniformly across the 24-month
window. `currency_orig` is preserved on every fact row so a re-stated
revenue is always reproducible.

**Why it's the simple-now choice:** every fact row gets a USD figure
with one well-known rule; nothing in the downstream silver / gold / API
ever needs to know about FX.

**Seam:** every FX multiplication in `code/transform/silver.py`
(`unit_price_orig * {fx}`, `retail_price * {fx}`) and the `fx_eur_to_usd`
read in `code/insights/insights.py` if it ever grows there.

**Future:** create `silver.dim_fx_daily(currency, date, rate_to_usd)`,
load from a free FX API (ECB / Open Exchange Rates) or a vendor feed;
replace the constant multiplication with a `LEFT JOIN dim_fx_daily ON
currency = currency_orig AND date = invoice_date`. The fall-back when a
rate is missing (weekends, holidays) is a forward-fill window function.

**Recorded in:** ADR 0002 (silver), design-doc §9.

---

## 4. Forecasting: per-series Holt-Winters / ARIMA / GBM

**Today:** seasonal-naive baseline + pooled `LinearRegression`
challenger; champion-by-MAPE per series (`gold.forecast_champion`).
Pooled LinReg is misspecified for ~24 monthly obs/series and loses
overall (~68% MAPE vs ~19% naive); it still wins 14 of 50 real series
where the seasonal pattern is noisy enough that a global trend pays off.
Served MAPE (avg per-series champion) = 13.59%.

**Seam:** every new model writes into `gold.forecast` with its own
`model = '<name>'` value; `gold.forecast_champion` re-derives without
any consumer change. The API/UI/LLM all read the champion table.

**Future (in rough order of expected ROI):**
- **Per-series Holt-Winters** (`statsmodels.tsa.holtwinters.ExponentialSmoothing`):
  cheap, handles multiplicative trend × seasonality, natural next
  challenger for monthly CPG data.
- **Per-series ARIMA** (`statsmodels.tsa.arima.model.ARIMA`):
  structurally more flexible than HW; handles autocorrelation explicitly.
- **Log-target LinReg**: current LinReg is additive. `log1p(revenue)` on
  the LHS makes the existing pooled model multiplicative — likely
  closes a chunk of the LinReg-vs-naive gap.
- **Gradient boosting with lag features** (`lightgbm` / `xgboost`):
  pools across series like LinReg but with non-linear interactions.
- **Hierarchical reconciliation** (top-down or MinT) once per-SKU /
  per-store forecasts exist.

**Recorded in:** ADR 0003 (forecasting note + champion rule), design-doc §11.

---

## 5. LLM: provider, prompt-engineering, tool-use

**Today:** OpenAI (`gpt-4o-mini` default via `OPENAI_MODEL`). Two
patterns:

1. `summarize_trends` — deterministic SQL builds the numbers; LLM only
   narrates. Hard rule: "use ONLY these figures."
2. `answer_question` — text-to-SQL; the SQL guard
   (`code/insights/sql_guard.py`) enforces single-statement, SELECT-only,
   no forbidden keywords, gold-schema-only, auto-LIMIT.

**Seam:** `code/insights/client.py::chat()` is the single function the
package goes through; `chat_fn=...` parameter on both public entry
points injects alternatives.

**Future:**
- **Provider swap** (Anthropic, Azure OpenAI, local): replace
  `code/insights/client.py::chat()`. Everything downstream is provider-
  agnostic (just messages + a string back).
- **Tool-use layer:** instead of free-form text-to-SQL, expose a
  fixed toolbox (`get_sales_by_X(...)`, `get_forecast(...)`) the LLM
  can call. Removes the SQL-guard surface area entirely; constrains
  the model to known-safe operations.
- **Few-shot prompts** keyed on the gold schema for better SQL quality.
- **Caching** on `summarize_trends` keyed on the numeric context hash —
  same numbers in, same prose out, no LLM call.

**Recorded in:** ADR 0003 (Revision + Insights note), design-doc §12.

---

## 6. API: auth, caching, rate-limits, observability

**Today:** thin FastAPI service. CORS wide-open for local + Streamlit
UI. No auth. No request-level caching. One DuckDB read-only connection
opened per request.

**Seam:**
- `code/api/app.py::create_app()` is the FastAPI factory — middleware
  goes in here.
- `code/api/deps.py` is where new per-request dependencies (current user,
  rate limiter, cache) land.
- Routes are thin, so wrapping every endpoint with `Depends(...)` is
  one edit per concern, not per route.

**Future:**
- **Auth:** JWT or API-key dependency (`Depends(get_current_user)`),
  read keys from `code/config.py` env. Tighten CORS `allow_origins`.
- **Caching:** Redis `Depends(get_cache)` keyed on
  `(path, frozenset(params))` — most `/sales/*` queries are cacheable
  for minutes.
- **Rate limits:** `slowapi` middleware against the same user key.
- **Observability:** OpenTelemetry middleware emitting traces +
  request metrics; structured JSON logging.
- **Connection pooling:** a single long-lived read-only DuckDB
  connection per worker process instead of per-request (DuckDB now
  supports it safely for reads).

**Recorded in:** ADR 0003 (API note + Extension points), design-doc §13.

---

## 7. Ingestion: full reload → incremental, time-partitioned loads

**Today:** `build_bronze()` drops and recreates the `bronze` schema on
every call. Sub-second for ~140 k rows.

**Seam:** `code/ingestion/bronze.py::DIM_AND_POS_TABLES` and the
invoice-union block — each is one CREATE TABLE AS SELECT.

**Future:**
- **Incremental loads:** add a `_source_mtime` metadata column,
  watermark per source file; new SELECT only appends rows past the
  watermark.
- **Time-partitioned bronze:** `bronze.invoices` partitioned by
  ingestion month — speeds late-arriving data and lets us archive old
  partitions to colder storage when raw volumes grow.
- **Schema-contract enforcement:** an explicit DDL per bronze table
  instead of letting `read_csv_auto` infer the column list, when sources
  arrive from systems we don't control.

**Recorded in:** ADR 0004 (bronze rule).

---

## 8. UI: Streamlit → richer SPA / mobile / embedded

**Today:** Streamlit thin client. Six tabs, every figure via the API.
~145 LOC of view code; no business logic.

**Seam:** all server state is HTTP; the API is the contract. Anything
that speaks HTTP can replace the UI.

**Future:**
- A React / Svelte SPA if interactive needs outgrow Streamlit's
  rerun-the-script model.
- A mobile companion via the same API.
- Embedded dashboards (Power BI / Tableau) — same OpenAPI surface +
  CORS already in place.

**Recorded in:** ADR 0003 (UI note), design-doc §14.

---

## 9. Deploy target

**Today:** `docker compose up` runs the full stack on one host. No CD;
the GitHub Actions workflow builds the image but does not push.

**Seam:** the same image runs all three services (`pipeline`, `api`,
`ui`) — only the `command` differs. Any container runtime (Kubernetes,
ECS, Cloud Run, Fly, Nomad) can take it unchanged.

**Future ADR will record the chosen target** plus the image-push +
deploy steps. The pipeline service likely becomes a scheduled job
(cron / Airflow / Prefect) while api + ui become long-lived
deployments.

**Recorded in:** ADR 0001 (CD as extension point).
