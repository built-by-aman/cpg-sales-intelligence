# Build Log (Claude-owned)

One entry per meaningful run. Newest entries at the bottom.

---

## 2026-06-22 — initial scaffold

**Request:** Set up a new top-level project `cpg-sales-intelligence/` as the AIA
Engineer CPG sales-intelligence skeleton. Structure, docs, logging, config, CI
only — no application logic and no data.

**Files created:**

- `README.md`, `CLAUDE.md`, `.gitignore`, `requirements.txt`, `pyproject.toml`,
  `Dockerfile`
- `.github/workflows/ci.yml`
- Package folders under `code/`: `data_gen/`, `ingestion/`, `transform/`,
  `forecasting/`, `insights/`, `api/`, `ui/` (each with `__init__.py`), plus
  `code/tests/` (no `__init__.py` — pytest rootdir discovery)
- No `code/__init__.py` and no `code/tests/__init__.py` — the name `code`
  collides with the Python stdlib module of the same name when made into a
  package, so packages under `code/` are reached via `pythonpath = ["code"]`
- `code/tests/test_scaffold.py` (placeholder; asserts each package imports)
- `data/{raw,bronze,silver,gold}/.gitkeep`
- `docs/design/design-doc.md`
- `docs/adr/0001-stack-and-data-layer.md`
- `docs/adr/0002-data-model.md`
- `docs/adr/0003-intelligence-api-ui.md`
- `logs/activity_log.md` (header only; human-owned from here on)
- `logs/build_log.md` (this file)

**Test result:** `pytest` — `1 passed in 0.38s` (single placeholder test
asserting each `code/` package is importable from the configured `pythonpath`).

**Git commits (this run):**

- `dea599f` chore: scaffold project skeleton (packages, medallion data dirs, configs)
- `31797f5` ci: add GitHub Actions pipeline (install · lint · pytest · docker build)
- `5f86139` docs: add README, project CLAUDE.md, design doc, and ADRs
- (this entry committed in a follow-up `chore(logs):` commit — see `git log`)

**Notes:** No application code in this commit by design. Next runs will fill in
`data_gen/` first (synthetic CPG generator → `data/raw/`), then `ingestion/`
(raw → bronze), then conformed dims + facts in `transform/`.

---

## 2026-06-22 — data foundation (synthetic generator for both facts)

**Request:** Add the data-foundation slice — a synthetic generator covering
both sell-in (invoices, line grain) and sell-out (POS, store × sku × week)
with seasonality / yearly trend / region differences baked in, plus the
listed quality issues. Tests, doc updates, single commit.

**Files created:**

- `code/data_gen/config.py` — `GenConfig` (seed=20260622, end_month=2026-05,
  n_months=24, quality knobs, designated pos_b customer id).
- `code/data_gen/utils.py` — `month_minus`, `days_in_month`,
  `mondays_between`, `format_date_mixed`.
- `code/data_gen/dimensions.py` — product / region_ref / customer / store /
  promo dimension builders; `STATE_DIRTY_VARIANTS` for dirty state strings.
- `code/data_gen/demand.py` — category-specific monthly seasonality, 8% YoY
  trend, region popularity multipliers, customer_type weighting, promo-lift
  index + lookup.
- `code/data_gen/invoices.py` — sell-in line builder, returns injection,
  dirtying pass (nulls, zeros, orphans, mixed dates, duplicates), pos_a/pos_b
  drift split.
- `code/data_gen/pos.py` — sell-out weekly builder with own (wider) noise.
- `code/data_gen/generate.py` — orchestrator; `generate_all(output_dir, seed)`.
- `code/data_gen/__init__.py`, `code/data_gen/__main__.py` — CLI surface
  (`python -m data_gen` writes to `data/raw/`).
- `code/tests/conftest.py` — session fixture runs the generator once into a
  tmp dir; reads pos_a / pos_b / pos_sellout as DataFrames.
- `code/tests/test_data_gen.py` — 19 acceptance tests covering schema, every
  baked-in quality issue, weekly Monday grain, ~24-month span (measured via
  the unambiguous ISO-date subset), and seed determinism.

**Files updated:**

- `docs/design/design-doc.md` — new §7 documenting the generator (file table,
  demand formula, quality issues, determinism). Old §7 (Ops) renumbered to §8;
  §8 (Extension points) renumbered to §9.
- `docs/adr/0002-data-model.md` — new "Implementation status" section noting
  that both facts are now materialised under `data/raw/`.

**Test result:** `pytest` — `20 passed in 9.43s`.

**Profile of `data/raw/` (default seed):**

- Dims: product_master=20, customer_master=14, store_region=60,
  region_ref=15, promo_calendar=30.
- Sell-in: invoices_pos_a = 13,922 rows, invoices_pos_b = 729 rows
  (drifted columns: `inv_no, date, cust_id, store, item_sku, qty, price,
  curr, channel`); 691 null unit_price, 210 null + 209 zero quantity, 287
  duplicate lines (combined), 429 returns, currencies USD + EUR present
  (pos_b is 100% EUR by design), orphan SKUs `GHOST-001..003` present.
- ISO-format date span: pos_a 2024-06-01 → 2026-05-31 (729 days, ~24 months).
- Sell-out: pos_sellout = 68,934 rows over 104 unique Mondays
  (2024-06-03 → 2026-05-25); 1,374 null units_sold; 342 duplicates.
- Sell-in vs sell-out units: 182,667 vs 94,735 (ratio ≈ 0.52) — the
  intentional gap that `gold_sellin_vs_sellout` will surface.

**Git commit (this run):** see `feat(data): synthetic invoice sell-in + POS sell-out generator` below in `git log`.

**Notes:** Two implementation notes worth flagging for future runs:

1. The mixed-format date column is intentionally ambiguous (DD/MM vs MM/DD
   on slash-separated values). The 24-month span test measures only the
   ISO-formatted subset to avoid testing assumptions about which
   interpretation a date parser picks for ambiguous strings — the
   real silver-layer transform will need a consistent parsing rule
   (recorded as future work).
2. Returns are injected BEFORE the dirtying pass, so a small fraction of
   negative-quantity rows may be nulled by the null_qty pass; current
   volumes leave ~400+ negative rows intact, well above the ≥1 test floor.

---

## 2026-06-22 — fix: POS sell-out conserves units against sell-in

**Request:** Cumulative sell-out / net sell-in was 0.52 — too large a
persistent gap to represent channel inventory over a 24-month window. Fix
the POS generator so sell-out is a principled function of the SAME demand
the invoices use, with a short lag, weekly smoothing, and noise, such that
cumulative POS ≈ 0.9–1.0 × cumulative NET sell-in and the gap becomes a
fluctuating inventory signal.

**Files updated (scope-limited to pos.py + config + test + two docs + the
one-line plumbing in generate.py):**

- `code/data_gen/config.py` — six new knobs on `GenConfig`:
  `pos_target_ratio_lo=0.95`, `pos_target_ratio_hi=1.00`,
  `pos_lag_weeks_min=1`, `pos_lag_weeks_max=3`, `pos_smooth_weeks=3`,
  `pos_noise_sigma=0.25`.
- `code/data_gen/pos.py` — rewritten. POS now uses the *same* demand
  formula as sell-in (including `customer_type_weight`) at weekly grain
  (`base/4.33`), then applies: (1) a deterministic per-store inventory lag
  of 1–3 weeks, (2) a trailing 3-week moving average, (3) lognormal weekly
  noise σ=0.25, (4) a global scale `target_ratio × Σ net_sellin / Σ raw_pos`
  where `target_ratio` is drawn deterministically from `[0.95, 1.00]`.
  0-unit rows are emitted (POS panels are dense), then the same light
  quality issues (~2% null `units_sold`, ~0.5% duplicates) are layered on.
- `code/data_gen/generate.py` — one-line plumbing change: now passes
  `invoices_df=invoices` to `build_pos` so the scaler can read the actual
  sell-in total. No other module changed.
- `code/tests/test_data_gen.py` — new test
  `test_cumulative_pos_conserves_against_net_sellin` asserts
  `0.85 ≤ cumulative POS / net sell-in ≤ 1.05`. Existing weekly-grain tests
  are unchanged — weekly ratios are intentionally allowed to swing both
  directions, since the swing IS the inventory signal.
- `docs/design/design-doc.md` — generator §7 rewritten to document the
  inventory-timing interpretation (lag + smooth + noise + global scale),
  replacing the earlier "wider noise" wording that implied a coverage gap.
- `docs/adr/0002-data-model.md` — Implementation-status section reframed:
  the gap is a timing signal that conserves at window level, not a
  coverage factor.

**Test result:** `pytest` — `21 passed in 12.21s`.

**New profile (default seed):**

- POS rows: 125,424 (up from 68,934 — every (store, sku, week) cell now
  emits a row, including 0-unit weeks; dupes and nulls layered on top).
- Cumulative NET sell-in units: 182,667
- Cumulative sell-out units    : 176,213
- **Window-level ratio sell-out / net sell-in: 0.965** (was 0.519; new
  conservation test floor 0.85, ceiling 1.05).
- Weekly ratio distribution (104 weeks compared, all-format date parsing):
  min 0.627, p10 0.790, median 1.007, p90 1.191, max 1.645.
- 53 weeks sell-out > sell-in, 51 weeks sell-out < sell-in — the gap
  fluctuates in both directions as designed.

**Git commit (this run):** see `fix(data): POS sell-out conserves units vs sell-in` in `git log`.

**Notes:** invoice generation, dimensions, demand, and utilities are
unchanged from CMD-04; the seed (`20260622`) is fixed so the invoice
artefacts under `data/raw/` are byte-identical to the previous run. Only
`pos_sellout.csv` changes.

---

## 2026-06-22 — bronze ingestion (raw → DuckDB)

**Request:** Build the ingestion layer that loads raw CSVs into a DuckDB
bronze schema inside a single warehouse file. Reconcile pos_b's schema
drift; preserve everything else (nulls, dupes, mixed dates, dual currency,
orphan SKUs) verbatim. Tests must PROVE no cleaning happened.

**Files added:**

- `code/ingestion/bronze.py` — `build_bronze(db_path, raw_dir)`. Drops and
  recreates the `bronze` schema (idempotent), loads each raw CSV via
  `read_csv_auto(path, all_varchar=True)` so messy values survive intact,
  stamps every row with `_source_file / _loaded_at / _ingest_run_id`
  (UUID4 per call). Invoices are unioned with the canonical column
  mapping for pos_b (`inv_no→invoice_id`, …, `curr→currency`).
- `code/ingestion/__init__.py` — re-exports.
- `code/ingestion/__main__.py` — CLI (`python -m ingestion`) defaulting to
  `data/warehouse.duckdb` + `data/raw/`.
- `code/tests/test_ingestion.py` — 13 new tests covering presence,
  metadata columns, uniform run id, invoice union row counts,
  source-file split, pos_b canonical-column mapping, mixed dates
  preserved, both currencies preserved, orphan SKUs preserved, and the
  two critical guarantees: **null unit_price count in bronze equals raw**
  and **duplicate-row count in bronze equals raw**. Plus idempotency on
  re-run and on in-place rebuild.
- `docs/adr/0004-bronze-ingestion-and-warehouse-file.md` — records the
  one-DuckDB-file decision (bronze/silver/gold schemas), the strict
  bronze rule, and the schema-drift mapping policy.
- `.gitattributes` — `* text=auto eol=lf` plus a few binary pins. Clears
  the per-commit "LF will be replaced by CRLF" warnings on Windows
  checkouts.

**Files updated:**

- `docs/design/design-doc.md` — new §8 "Bronze ingestion" documenting the
  one-file lakehouse, the bronze rule, the table list, metadata columns,
  and the schema-drift mapping. Old §8 (Ops) renumbered to §9, §9
  (Extension points) to §10.
- `CLAUDE.md` — `data/` layout updated to reflect the single
  `warehouse.duckdb` file replacing the unused `bronze/silver/gold/`
  sub-folders, and the hard-rule list now spells out the bronze rule
  with an ADR-0004 reference.

**Test result:** `pytest` — `34 passed in 16.15s` (was 21; added 13
ingestion tests).

**Bronze profile (`data/warehouse.duckdb`):**

| Bronze table              | Rows    | Source                           |
|---------------------------|---------|----------------------------------|
| `bronze.product_master`   | 20      | `product_master.csv`             |
| `bronze.customer_master`  | 14      | `customer_master.csv`            |
| `bronze.store_region`     | 60      | `store_region.csv`               |
| `bronze.region_ref`       | 15      | `region_ref.csv`                 |
| `bronze.promo_calendar`   | 30      | `promo_calendar.csv`             |
| `bronze.pos_sellout`      | 125,424 | `pos_sellout.csv`                |
| `bronze.invoices`         | 14,651  | `invoices_pos_a.csv ∪ pos_b.csv` |

Dirt-preservation checks (raw vs bronze):

- `bronze.invoices` row count = 14,651 = 13,922 (pos_a) + 729 (pos_b) ✓
- null `unit_price` rows = 731 in both raw and bronze ✓
- duplicate canonical-row count = 287 in both raw and bronze ✓
- `_source_file` cleanly splits 13,922 / 729 between pos_a and pos_b ✓
- pos_b rows have non-null canonical columns for every row (schema-drift
  mapping applied correctly) ✓

**Git commit (this run):** see `feat(ingestion): raw → bronze loaders with schema-drift mapping` in `git log`.

**Notes:**

1. DuckDB's `read_csv_auto` with `all_varchar=True` still respects the
   default `nullstr=""` — empty CSV cells become SQL `NULL`. That is what
   lets the null-preservation test align exactly with `pd.isna()` counts
   on the raw CSVs.
2. The `bronze/`, `silver/`, `gold/` sub-folders under `data/` are now
   vestigial — actual layered data lives in `data/warehouse.duckdb`. The
   sub-folders remain because their `.gitkeep` files were committed in
   CMD-03 and no current code reads them; removing them is a follow-up
   for the silver-layer commit if anyone wants the layout cleaner.

---

## 2026-06-22 — silver transform (bronze → cleaned/conformed)

**Request:** Build the silver schema — typed, conformed, deduplicated,
non-destructive. Every dropped row lands in `silver.rejects` with a reason.
Cleaning is auditable end-to-end; row counts reconcile exactly.

**Files added:**

- `code/transform/config.py` — `SilverConfig` (FX, date window),
  `STATE_NORMALIZATION` map, `UNKNOWN_SKU` constant.
- `code/transform/silver.py` — `build_silver(db_path, cfg)` orchestrator
  plus all builders: dim_product (with UNKNOWN member, AVG list_price),
  dim_customer (title-cased names), dim_store (states normalised via
  CASE expression generated from `STATE_NORMALIZATION`), dim_date (built
  AFTER facts so its range tracks the cleaned data); fact_sell_in
  (dedup → date parse → qty check → impute/FX/orphan-map/return-flag);
  fact_sell_out (dedup → null-units reject → type-cast + FX); rejects
  table with JSON payloads.
- `code/transform/__init__.py`, `code/transform/__main__.py` — CLI
  defaulting to `data/warehouse.duckdb`.
- `code/tests/test_transform.py` — 24 acceptance tests (see ledger below).

**Files updated:**

- `docs/design/design-doc.md` — new §9 "Silver transform" documenting the
  table list, pipeline steps in order, reconciliation guarantee, and the
  FX-as-simplification note. Ops + Extension-point sections renumbered.
- `docs/adr/0002-data-model.md` — new "Silver (2026-06-22)" section
  recording the UNKNOWN dim member rule and the FX simplification.
- `README.md` — quickstart now shows `pip install -e .` (and the
  `PYTHONPATH=code` alternative for each shell), plus the three CLIs in
  order: `data_gen → ingestion → transform`. Notes Docker sets PYTHONPATH.

**Test result:** `pytest` — `58 passed in 20.99s` (was 34; added 24
transform tests).

**Cleaning ledger:**

`fact_sell_in`:

| Step                                | Before  | After  | Δ (rejected) |
|-------------------------------------|---------|--------|--------------|
| bronze input                        | 14,651  | —      | —            |
| dedup (`reject_reason=duplicate`)   | 14,651  | 14,364 | -287         |
| date parse                          | 14,364  | 14,364 | 0 (no unparseable rows in this run) |
| null quantity (`null_quantity`)     | 14,364  | 14,149 | -215         |
| zero quantity (`zero_quantity`)     | 14,149  | 13,934 | -215         |
| **final fact rows**                 | —       | **13,934** | — |

Within the final fact: 700 prices imputed (from `dim_product.list_price`),
69 orphan SKUs mapped to UNKNOWN, 1,370 EUR rows converted to USD via the
fixed `EUR→USD = 1.0870` rate, 422 returns flagged (negative `revenue_usd`).

`fact_sell_out`:

| Step                                  | Before   | After   | Δ (rejected) |
|---------------------------------------|----------|---------|--------------|
| bronze input                          | 125,424  | —       | —            |
| dedup (`duplicate`)                   | 125,424  | 124,800 | -624         |
| null `units_sold` (`null_units_sold`) | 124,800  | 122,304 | -2,496       |
| **final fact rows**                   | —        | **122,304** | — |

`silver.rejects` breakdown by source · reason:

| Source              | Reason            | Rows  |
|---------------------|-------------------|-------|
| bronze.invoices     | duplicate         | 287   |
| bronze.invoices     | null_quantity     | 215   |
| bronze.invoices     | zero_quantity     | 215   |
| bronze.pos_sellout  | duplicate         | 624   |
| bronze.pos_sellout  | null_units_sold   | 2,496 |
| **total**           |                   | **3,837** |

**Row accounting reconciles exactly:**

```
bronze.invoices    (14,651)  = fact_sell_in   (13,934)  + rejects (717)    ✓
bronze.pos_sellout (125,424) = fact_sell_out  (122,304) + rejects (3,120)  ✓
```

**Referential integrity (0 unresolved keys on every join):**

```
fact_sell_in.sku         → dim_product.sku        : 0
fact_sell_in.store_id    → dim_store.store_id     : 0
fact_sell_in.customer_id → dim_customer.customer_id: 0
fact_sell_in.invoice_date → dim_date.date         : 0
fact_sell_out.sku        → dim_product.sku        : 0
fact_sell_out.store_id   → dim_store.store_id     : 0
fact_sell_out.week_start → dim_date.date          : 0
```

**dim_store states (all 15 canonical, ∈ bronze.region_ref):**

```
['CA','FL','GA','IL','MA','MI','MO','NC','NY','OH','OR','PA','TX','VA','WA']
```

`California / calif. / Calif`, `New York / N.Y.`, `Texas / tex.`,
`Florida / Fla.` all cleaned in place via the CASE expression generated
from `STATE_NORMALIZATION`.

**Git commit (this run):** see `feat(transform): bronze → silver cleaning, conformed dims + facts + rejects` in `git log`.

**Notes:**

1. **`strptime` vs `try_strptime`:** the first silver build crashed because
   DuckDB's `strptime` raises on parse failure even when wrapped in
   `TRY_CAST`. Switched to `try_strptime`, which returns NULL on failure
   and lets COALESCE choose the next candidate format.
2. **Orphan + null-price imputation:** initial implementation joined on
   `bronze.product_master` for imputation, leaving 5 orphan+null-price rows
   with NULL `unit_price_usd`. Fixed by joining on `silver.dim_product`
   instead (the UNKNOWN member carries the AVG list price), so every fact
   row gets a usable USD price while `price_imputed` + `sku_unknown` still
   honestly flag both the imputation and the orphan status.
3. **Returns inflation:** raw `returns_flagged` count is 422 (vs the ~429
   generated). The small loss comes from duplicate-row dedup removing a
   handful of negative-quantity duplicates, and a few being caught by
   null/zero-quantity rejects. Test allows the range `[300, 500]`.

---

## 2026-06-23 — gold marts (silver → business-ready)

**Request:** Build the gold schema — five marts (`fact_sales`,
`sales_by_geo`, `sales_by_category`, `sales_yoy`, `sellin_vs_sellout`) the
API and dashboard query directly. Built entirely by joining silver to its
dims; no new business logic, returns net through naturally.

**Files added:**

- `code/transform/gold.py` — `build_gold(db_path)`. Drops + recreates the
  `gold` schema (idempotent). Builds the five marts as ordered DuckDB SQL
  `CREATE TABLE AS SELECT` statements:
  * `gold.fact_sales` — denormalised JOIN of fact_sell_in × all silver dims.
  * `gold.sales_by_geo` — UNION ALL of sell_in + sell_out aggregated at
    `(region, state, year, month)` under a `metric_type` column.
  * `gold.sales_by_category` — same shape with `(category, sub_category)`.
  * `gold.sales_yoy` — `LAG()` over `(metric_type, state)` ordered by year,
    with `yoy_pct = (rev - prior)/prior` (NULL when prior is NULL/0).
  * `gold.sellin_vs_sellout` — FULL OUTER JOIN of sell_in vs sell_out unit
    aggregates at `(region, year, month)`, with `gap_units` and `ratio`.
- `code/tests/test_gold.py` — 20 acceptance tests (see below).

**Files updated:**

- `code/transform/__init__.py` — re-exports `build_gold` and `GOLD_TABLES`.
- `code/transform/__main__.py` — added `--layer silver|gold|all` arg
  (default `all`); `python -m transform` now runs silver then gold by default.
- `docs/design/design-doc.md` — new §10 "Gold marts" documenting the mart
  table, the single `metric_type` axis convention, YoY semantics, the
  `sellin_vs_sellout` conservation contract, and the reconciliation
  guarantee. Ops + Extension-points sections renumbered.
- `docs/adr/0002-data-model.md` — new "Gold (2026-06-23)" section.

**Test result:** `pytest` — `78 passed in 24.76s` (was 58; added 20 gold tests).

**Gold mart counts:**

| Mart                       | Rows    |
|----------------------------|---------|
| `gold.fact_sales`          | 13,934  |
| `gold.sales_by_geo`        | 720     |
| `gold.sales_by_category`   | 4,853   |
| `gold.sales_yoy`           | 90      |
| `gold.sellin_vs_sellout`   | 120     |

Shape checks: 15 states × 24 months × 2 metrics = 720 (sales_by_geo) ✓;
5 categories × 4 sub-cats × 5 regions × 24 months × 2 metrics ≈ 4,800
(sales_by_category, actual 4,853 with a few region-period gaps); 15 states
× 3 calendar years × 2 metrics = 90 (sales_yoy) ✓; 5 regions × 24 months =
120 (sellin_vs_sellout) ✓.

**Reconciliation against silver (diff = 0.00 everywhere):**

| Check                                                    | silver        | gold          | diff |
|----------------------------------------------------------|---------------|---------------|------|
| sell_in revenue  · silver vs sales_by_geo                |   1,114,380.49 |   1,114,380.49 | 0.00 |
| sell_in revenue  · silver vs sales_by_category           |   1,114,380.49 |   1,114,380.49 | 0.00 |
| sell_out revenue · silver vs sales_by_geo                |   1,750,036.21 |   1,750,036.21 | 0.00 |
| sell_out revenue · silver vs sales_by_category           |   1,750,036.21 |   1,750,036.21 | 0.00 |
| sell_in units    · silver vs sales_by_geo                |     178,859.00 |     178,859.00 | 0.00 |
| sell_out units   · silver vs sales_by_geo                |     175,321.00 |     175,321.00 | 0.00 |

**YoY sample (state = CA, all metrics × years):**

| metric   | year | revenue    | prior_year_revenue | yoy_pct  |
|----------|------|------------|--------------------|----------|
| sell_in  | 2024 |  23,018.64 | NULL               | NULL     |
| sell_in  | 2025 |  42,164.85 |  23,018.64         | +83.18%  |
| sell_in  | 2026 |  17,858.63 |  42,164.85         | −57.65%  |
| sell_out | 2024 |  37,632.83 | NULL               | NULL     |
| sell_out | 2025 |  67,383.19 |  37,632.83         | +79.05%  |
| sell_out | 2026 |  27,826.71 |  67,383.19         | −58.70%  |

(2024 and 2026 are partial years — data starts 2024-06 and ends 2026-05 —
so the YoY arithmetic looks dramatic but is mathematically correct.
`yoy_pct` is stored as a ratio; the table shows it as a percent.)

**`sellin_vs_sellout` sample (gap fluctuates both directions):**

| region   | year | month | sell_in | sell_out | gap   | ratio |
|----------|------|-------|---------|----------|-------|-------|
| Central  | 2025 | 7     | 1,186   | 1,278    | −92   | 1.078 |
| North    | 2024 | 12    | 1,979   | 1,813    | +166  | 0.916 |
| West     | 2025 | 1     | 908     | 930      | −22   | 1.024 |
| West     | 2025 | 6     | 1,489   | 1,331    | +158  | 0.894 |
| West     | 2025 | 12    | 1,309   | 1,155    | +154  | 0.882 |

Cumulative across all region-months: sell_in_units = 178,859;
sell_out_units = 175,321; **ratio = 0.9802** (within the [0.85, 1.05]
conservation band).

**Git commit (this run):** see `feat(transform): gold marts (fact_sales, by_geo, by_category, yoy, sellin_vs_sellout)` in `git log`.

**Notes:** no new build errors this run. The whole pipeline (raw → bronze
→ silver → gold) takes ~12 s end-to-end on this machine — well under the
"re-run on a laptop" target.

---

## 2026-06-23 — forecasting slice + env-loaded config

**Request:** Build the predictive (ML/stats) engine for monthly revenue
per `(metric_type, category, region)` — seasonal-naive baseline plus
pooled LinReg challenger, backtested at MAPE, refit, project 6 months,
write `gold.forecast(_metrics)`. Plus a small env-loaded config so the
upcoming LLM slice has a home for an `OPENAI_API_KEY`. NO LLM logic here.

**Files added:**

- `code/config.py` — top-level `AppConfig` loaded from environment + `.env`
  (via `python-dotenv`). Exposes `openai_api_key`, `db_path`, `raw_dir`,
  `fx_eur_to_usd`. `require_openai_key()` raises a clear error if the key
  is missing — no silent fallback. Importable as `from config import CONFIG`.
- `code/forecasting/forecast.py` — `build_forecast(db_path)`. Loads the
  monthly panel from `gold.sales_by_category`, runs per-series 3-month
  backtest on seasonal-naive + pooled `LinearRegression` (features: `t`,
  month one-hot, category, region, metric_type), computes per-series +
  overall MAPE, refits both models on the full panel, projects
  `FORECAST_HORIZON = 6` months. Writes `gold.forecast` and
  `gold.forecast_metrics` (idempotent — DROP + CREATE). Deterministic:
  `RANDOM_SEED = 20260623`; LinearRegression has no stochastic init.
- `code/forecasting/__init__.py`, `__main__.py` — CLI: `python -m forecasting`
  defaults to `CONFIG.db_path`.
- `code/tests/test_forecasting.py` — 14 acceptance tests (see ledger).
- `.env.example` — committed template with `OPENAI_API_KEY=` (empty) and
  commented-out overrides for `WAREHOUSE_DB`, `RAW_DIR`, `FX_EUR_TO_USD`.

**Files updated:**

- `docs/adr/0003-intelligence-api-ui.md` — Revision section recording the
  LLM provider switch from **Anthropic Claude → OpenAI** (env key
  `OPENAI_API_KEY`; never hardcoded). The intelligence/API/UI contract is
  unchanged; only the provider name and env var change. Added a
  "Forecasting implementation note" section recording the live state and
  the seasonal-naive-beats-linreg current result.
- `docs/design/design-doc.md` — every prior Anthropic Claude reference
  switched to OpenAI (architecture diagram + §4.2 provider line). New
  §11 "Forecasting" documenting inputs, both models with feature lists,
  the backtest, the forecast horizon, hard rules (no hardcoded
  predictions; seed fixed; idempotent rebuild), and the current MAPE
  state. Ops + Extension-points sections renumbered to §12, §13.
- `README.md` — quickstart adds `cp .env.example .env` and
  `python -m forecasting` to the pipeline sequence; notes that the
  OpenAI key is only required by the upcoming `insights/` slice.

**`.gitignore`:** already covers `.env` with a `!.env.example` exemption
from CMD-03; no change needed.

**Test result:** `pytest` — `92 passed in 33.90s` (was 78; added 14
forecasting tests).

**Forecasting profile:**

```
panel rows         : 1,255 across 55 series (5 cat × 5 region × 2 metric
                     + 5 UNKNOWN-category series for sell_in orphans)
holdout            : 3 months per series
forecast horizon   : 6 months per series
overall MAPE       : seasonal_naive = 18.68%   linreg = 68.07%
gold.forecast      : 660 rows  (55 series × 6 months × 2 models)
gold.forecast_metrics: 112 rows  (2 overall + 55 series × 2 models)
```

The challenger (LinReg) does not beat the baseline on this run; under the
"challenger must beat baseline to be promoted" rule (ADR 0003) the
production forecaster today would be seasonal-naive. The LinReg numbers
are still written so the dashboard can show both — the rule lives at
promotion time, not at training time.

**Git commit (this run):** see `feat(forecasting): seasonal-naive + pooled LinReg, backtest, refit, gold.forecast(_metrics)` in `git log`.

**Notes:**

1. **Per-series holdout (not global).** First implementation used a global
   cutoff (`max_date - 3 months`). The orphan UNKNOWN-category panel has
   only sell_in series that may not span the last 3 calendar months — they
   were silently excluded from MAPE. Switched to per-series rank-from-end
   holdout so every series contributes to `gold.forecast_metrics`.
2. **Date vs datetime test bug.** A test compared
   `DATE_TRUNC('month', invoice_date)` (returns TIMESTAMP) to a Python
   `date` from `gold.forecast.forecast_month`. Cast `DATE_TRUNC(…)::DATE`
   in the test to keep both sides as `date`.
3. **LLM provider switch is amendment, not historical rewrite.** ADR 0001
   still records the original "Anthropic Claude" choice. ADR 0003's new
   Revision section is the current decision; design-doc text is updated
   in place. This keeps the audit trail honest without leaving stale
   wording around the live codebase.

---

## 2026-06-23 — per-series champion selection (gold.forecast_champion)

**Request:** Promote the lower-MAPE model **per series** to "the forecast"
the rest of the system serves. Materialise `gold.forecast_champion` from
`gold.forecast` + `gold.forecast_metrics`. Exclude the UNKNOWN category
(it's the orphan-SKU bucket, not a real category). Document the rule and
the honest result of the pooled LinReg's overall loss.

**Files updated:**

- `code/forecasting/forecast.py` — added `_build_champion(con)` (called
  at the end of `build_forecast`). Pure SQL: per-series `ROW_NUMBER` over
  `gold.forecast_metrics` ordered by `mape ASC NULLS LAST, model ASC`
  (tie-break: `linreg` wins alphabetically — deterministic). Filters
  `category NOT IN EXCLUDED_CATEGORIES = ('UNKNOWN',)`. Joins back to
  `gold.forecast` so the champion's 6 forecast rows for each series land
  in `gold.forecast_champion` with `champion_model` and `champion_mape`
  carried alongside the original `lower / upper` bands. Returns a
  `champion` dict in the run summary.
- `code/forecasting/__init__.py` — re-exports `EXCLUDED_CATEGORIES`.
- `code/tests/test_forecasting.py` — 6 new tests:
  * schema of `gold.forecast_champion`
  * UNKNOWN excluded
  * exactly `FORECAST_HORIZON` rows per series, one model each
  * champion model is the argmin MAPE in `gold.forecast_metrics`
  * champion `predicted_revenue_usd` / `lower` / `upper` come byte-equal
    from the matching row of `gold.forecast` (no recomputation)
  * the avg served MAPE ≤ each single-model average over the same series.

**Files updated (docs):**

- `docs/adr/0003-intelligence-api-ui.md` — extended the forecasting note
  with the per-series champion promotion rule, the honest "pooled LinReg
  is misspecified for ~24 monthly obs" diagnosis, the 14-of-50 series
  LinReg still wins on, the 13.59% served MAPE, and a fuller Extension
  points list (per-series Holt-Winters / ARIMA, log-target LinReg,
  gradient boosting).
- `docs/design/design-doc.md` — §11 'Forecasting' replaced the
  "challenger lost overall" paragraph with the per-series champion rule,
  the `gold.forecast_champion` schema, the UNKNOWN exclusion, and the
  served-MAPE comparison.

**Test result:** `pytest` — `98 passed in 34.36s` (was 92; added 6
champion tests).

**Champion summary:**

| Model           | Series won |
|-----------------|------------|
| seasonal_naive  | 36         |
| linreg          | 14         |
| **total real**  | **50**     |
| UNKNOWN excluded | 5 (not served) |

Served MAPE comparison (real series only):

| Statistic                                  | MAPE   |
|--------------------------------------------|--------|
| served (avg per-series champion)           | 13.59% |
| seasonal_naive — avg per-series MAPE       | 15.09% |
| linreg        — avg per-series MAPE        | 29.25% |
| seasonal_naive — overall MAPE (all series) | 18.68% |
| linreg        — overall MAPE (all series)  | 68.07% |

`gold.forecast_champion` has 300 rows (50 series × 6 months × 1 champion
model per series). UNKNOWN-category rows in `gold.forecast_champion` = 0.

**Sample champion picks (matching the report block):**

- `sell_in / Dairy / North` → champion **linreg**, MAPE 10.86% (beats
  seasonal_naive at 14.28% for this series).
- `sell_out / Beverages / West` → champion **seasonal_naive**, MAPE 7.53%
  (beats linreg at 22.67%).
- `sell_in / Confectionery / West` → champion **seasonal_naive**, MAPE
  21.12% (beats linreg at 43.28%).

**Git commit (this run):** see `feat(forecasting): per-series champion selection by backtest MAPE` in `git log`.

**Notes:** the brief was titled CMD-08 in the user's framing but it follows
the CMD-08 forecasting commit. The champion-selection rule deliberately
does NOT change the underlying `gold.forecast` or `gold.forecast_metrics`
contents — those continue to carry both models so the dashboard can render
loser vs winner side-by-side. Only `gold.forecast_champion` is new.

---

## 2026-06-23 — insights slice (OpenAI NL summaries + guarded text-to-SQL)

**Request:** Build the LLM/AI library at `code/insights/` (OpenAI). Two
public functions:
- `summarize_trends(filters)` — deterministic SQL builds the numeric
  context; the LLM writes prose without inventing figures.
- `answer_question(question)` — text-to-SQL with a strict guard, executed
  read-only, then the LLM phrases the answer using only the returned rows.

CI must run with zero live API calls — tests mock the LLM.

**Files added:**

- `code/insights/client.py` — OpenAI wrapper. Lazy import of `openai`,
  reads `OPENAI_API_KEY` from env on every `get_client()` call (so test
  fixtures can `monkeypatch.delenv` and the next call raises a friendly
  `RuntimeError`, not a traceback from inside the SDK). `chat(messages,
  …)` is the **single seam** the package goes through — both public
  entry points accept a `chat_fn=...` override so tests inject stubs.
- `code/insights/sql_guard.py` — `validate_sql(raw)` returning a
  `GuardResult(ok, sql, reason)`. Rules: single statement (no embedded
  `;`); root parses as SELECT (sqlglot, DuckDB dialect); no forbidden
  keywords (`INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, ATTACH,
  DETACH, COPY, PRAGMA, SET, TRUNCATE, GRANT, REVOKE, EXECUTE, VACUUM,
  REPLACE`) in comment-stripped SQL; every `Table` reference in `gold.*`
  (CTE aliases allowed); auto-`LIMIT 1000` when absent. Plus
  `extract_sql(text)` which unwraps ```sql … ``` fences from LLM output.
- `code/insights/insights.py` — `compute_summary_context(con, filters)`
  (pure SQL helper) builds yoy_by_metric / top_movers_up / top_movers_down
  / forecast_direction. `summarize_trends(filters, *, chat_fn=None,
  db_path=None)` calls it and asks the LLM for a 3–5 sentence paragraph
  with a "use ONLY these numbers" system prompt. `answer_question(q, *,
  chat_fn=None, db_path=None)` does two LLM round-trips: SQL generation,
  guard validation, read-only execution, then phrasing.
- `code/insights/__init__.py`, `__main__.py` — re-exports + CLI:
  `python -m insights summarize [--region …] [--category …] [--metric …]`
  and `python -m insights ask "<question>"`.
- `code/tests/test_insights.py` — 18 acceptance tests, all mocked. Cover
  guard rules (one test per rejected form: non-SELECT, multi-statement,
  DROP, INSERT, non-gold-table, unqualified-table), guard acceptances
  (plain SELECT, CTE, comment with banned keyword, auto-LIMIT),
  end-to-end `answer_question` with a two-call mock (SQL → rows →
  phrased answer), end-to-end `summarize_trends` asserting exactly one
  LLM call and the JSON numbers block reaching the user message, the
  guard-reject-safe-message path, and the friendly missing-key error.

**Files updated:**

- `requirements.txt` — swapped `anthropic==0.40.0` for `openai==1.61.0`
  (provider change from CMD-09); added `sqlglot==30.0.3` for the
  read-only SELECT guard.
- `docs/adr/0003-intelligence-api-ui.md` — new "Insights implementation
  note (2026-06-23)" section documenting both functions, the five guard
  rules, the chat_fn dependency-injection seam, and the friendly
  RuntimeError contract.
- `docs/design/design-doc.md` — new §12 "Insights" covering the two
  entry points, the deterministic-numbers contract, the guard rules,
  and the test strategy. Ops / Extension-points renumbered to §13, §14.
- `README.md` — quickstart adds `python -m insights summarize …` and
  `python -m insights ask …`. Updated "OPENAI_API_KEY required by …"
  blurb to point at the insights CLI.

**Test result:** `pytest` — `116 passed in 37.08s` (was 98; added 18
insights tests).

**Guard rule demonstration (from tests, all PASS):**

| Input SQL                                              | Result | reason                                        |
|--------------------------------------------------------|--------|-----------------------------------------------|
| `SELECT * FROM gold.fact_sales LIMIT 5`                | OK     | —                                             |
| `SELECT region, SUM(...) FROM gold.sales_by_geo GROUP BY 1` | OK | + `LIMIT 1000` auto-appended                  |
| `DROP TABLE gold.fact_sales`                           | REJECT | `forbidden keyword: DROP`                     |
| `SELECT 1; SELECT 2`                                   | REJECT | `multiple statements detected (embedded ';')` |
| `INSERT INTO gold.fact_sales VALUES (1)`               | REJECT | `forbidden keyword: INSERT`                   |
| `UPDATE gold.fact_sales SET revenue_usd = 0`           | REJECT | `forbidden keyword: UPDATE`                   |
| `SELECT * FROM silver.fact_sell_in LIMIT 1`            | REJECT | `table reference outside gold.*: silver.fact_sell_in` |
| `SELECT * FROM fact_sales LIMIT 1`                     | REJECT | `unqualified table fact_sales (must be gold.<table>)` |
| `WITH t AS (SELECT ... FROM gold.sales_by_geo) ...`    | OK     | CTE allowed                                   |
| `SELECT * FROM gold.fact_sales /* DROP */ LIMIT 3`     | OK     | comment stripped before keyword scan          |

**Mocked end-to-end `answer_question` demonstration:**

```
question : "Which region had the highest sell-in revenue in 2025?"
mock LLM (call 1, SQL gen) → returns inside a ```sql fence:
    SELECT region, SUM(revenue_usd) AS revenue
    FROM gold.sales_by_geo
    WHERE metric_type = 'sell_in' AND year = 2025
    GROUP BY region ORDER BY revenue DESC
guard accepts; appends LIMIT 1000.
DuckDB (read-only) runs it; returns 5 region rows.
mock LLM (call 2, phrasing) → "The West region had the highest sell-in revenue in 2025."
result = {'generated_sql': '... LIMIT 1000', 'rows': [...], 'answer': 'West …', 'guard_reason': None}
```

The reject path is exercised too: when the mock returns `DROP TABLE …`,
the guard rejects, the second LLM call is skipped, and the user gets
`"I generated a query but it didn't pass the safety check: forbidden
keyword: DROP. Please try rephrasing."`.

**Git commit (this run):** see `feat(insights): OpenAI NL summaries + guarded text-to-SQL Q&A over gold` in `git log`.

**Notes:**

1. **No live API calls in CI.** Both `summarize_trends` and
   `answer_question` accept `chat_fn=`. Tests pass a closure that
   captures the messages and returns a known string. `get_client()` is
   only called when no `chat_fn` is supplied, so no real OpenAI SDK
   instantiation happens during tests.
2. **Key is read every call**, not cached, so `monkeypatch.delenv` works
   inside a test without reloading any module. CONFIG-level caching
   would have broken the missing-key test.
3. **`sqlglot` version pinned at 30.0.3** to match the locally
   installed major; bumped from the conservative target in the brief.
   API stable enough that the move was zero-cost.
4. **anthropic removed from requirements.** ADR 0001 still names it as
   the original choice (historical); ADR 0003's Revision (CMD-09) and
   the insights code make OpenAI the live provider. Keeping anthropic
   in requirements.txt would be misleading.

---

## 2026-06-23 — FastAPI service (`code/api/`)

**Request:** Build the HTTP API in `code/api/` — thin routers over
gold + forecast + insights. CORS for the Streamlit UI. Auto `/docs`.
All `/insights/*` tests must mock the LLM.

**Files added (under `code/api/`):**

- `app.py`           FastAPI factory + CORS middleware + router
                     registration. Exports module-level `app`.
- `deps.py`          `get_db_path()` / `get_chat_fn()` — the two seams
                     tests override via `app.dependency_overrides`.
- `db.py`            `read_only_connection(db_path)` context manager;
                     `df_to_records(df)` that round-trips through pandas'
                     `to_json` to render NaN as `null` and convert
                     numpy / Decimal / Timestamp to native Python.
- `models.py`        Pydantic request + response models. `_Envelope`
                     `{count: int, rows: list[dict]}` shared across the
                     read endpoints; `NarrateRequest/Response`,
                     `AskRequest/Response` for insights.
- `services.py`      Pure functions over DuckDB. Every WHERE clause
                     parameterised via `(CAST(? AS …) IS NULL OR col = ?)`.
                     Five service functions: `get_sales_by_geo`,
                     `get_sales_by_category`, `get_sales_yoy`,
                     `get_sales_gap`, `get_forecast`.
- `routes_health.py` `GET /health` → `{"status": "ok"}`.
- `routes_sales.py`  `/sales/{by-geo,by-category,yoy,gap}` + `/forecast`.
                     Routes are 1-line: parse query → service → envelope.
- `routes_insights.py` `POST /insights/{narrate,ask}` calling
                       `summarize_trends` / `answer_question` with the
                       injected `chat_fn`.
- `__init__.py`, `__main__.py` — re-exports + uvicorn CLI launcher.

**Tests (13 new in `code/tests/test_api.py`, all via TestClient):**

- `/health` returns 200 + `{"status": "ok"}`.
- `/docs` renders (200); `/openapi.json` advertises all 8 expected paths.
- `/sales/by-geo`: row shape + filters honored.
- `/sales/by-geo` total reconciles against a direct
  `SELECT SUM(revenue_usd) FROM gold.sales_by_geo` (diff < 0.01).
- `/sales/by-category`, `/sales/yoy`, `/sales/gap`: row shape + earliest
  year carries NULL prior in YoY + region filter honored.
- `/forecast`: returns FORECAST_HORIZON=6 rows with one champion model
  per series; UNKNOWN category absent.
- `/insights/narrate`: stub `chat_fn` injected via
  `app.dependency_overrides[get_chat_fn]`; asserts exactly one LLM call
  and the JSON numbers reach the user message.
- `/insights/ask` end-to-end: two-call stub (SQL → guard → DuckDB →
  phrased answer); auto-LIMIT appended; both LLM calls happen.
- `/insights/ask` unsafe path: stub returns `DROP TABLE`; route returns
  `rows=[]`, populates `guard_reason`, makes only one chat call.

**Files updated:**

- `pyproject.toml` — `B008` added to the per-file-ignores for
  `code/api/routes_*.py`. FastAPI's `Depends(...)` and `Query(...)` in
  argument defaults are the framework contract, not the bug B008
  warns about.
- `docs/design/design-doc.md` — new §13 'API' documenting the eight
  endpoints, the parameterised-SQL contract, the read-only DB rule,
  the dependency injection seams, CORS, and the uvicorn boot command.
  Ops + Extension-points sections renumbered to §14, §15.
- `docs/adr/0003-intelligence-api-ui.md` — new 'API implementation
  note (2026-06-23)' section confirming the architecture matches the
  ADR contract (thin routers, imported modules, read-only DB,
  dependency-injection seams for tests).
- `README.md` — quickstart adds `uvicorn api.app:app` and
  `python -m api` to the boot sequence; bumped the test count from
  "116 tests" to "129 tests".

**Test result:** `pytest` — `129 passed in 40.74s` (was 116; added 13
API tests).

**OpenAPI route count:** 8 application paths (`/health`,
`/sales/by-geo`, `/sales/by-category`, `/sales/yoy`, `/sales/gap`,
`/forecast`, `/insights/narrate`, `/insights/ask`); plus `/docs`,
`/docs/oauth2-redirect`, `/redoc`, `/openapi.json` from FastAPI.

**`/sales/by-geo` reconciliation:** API total for
`metric_type='sell_in'` matches `SUM(revenue_usd) FROM gold.sales_by_geo
WHERE metric_type='sell_in'` to 4 decimals — asserted in
`test_sales_by_geo_reconciles_against_direct_gold_total`.

**Git commit (this run):** see `feat(api): FastAPI endpoints for sales, forecast, insights` in `git log`.

**Notes:**

1. **B008 vs framework contract.** Ruff's `B008` rule ("don't call
   functions in argument defaults") flagged every `Depends(...)` and
   `Query(...)` in the route signatures. That IS the FastAPI contract
   (the framework introspects argument defaults to wire dependency
   resolution); suppressing the rule for `code/api/routes_*.py` is the
   right call, not changing the routes.
2. **`forecast_month` JSON serialisation.** Pandas `.to_json(date_format='iso')`
   emits dates as `"2026-06-01T00:00:00.000"`. That's structurally
   correct ISO 8601 but cosmetically noisy for a date-only column.
   Acceptable for v0.1 — a future date-only formatter is an open
   Extension point.
3. **`tmp_path_factory.mktemp` for the test DB.** Building the full
   pipeline + forecast inside a `session`-scoped fixture takes ~7s
   once; all 13 API tests share that warehouse via `dependency_overrides`.

---

## 2026-06-23 — Streamlit UI (`code/ui/`)

**Request:** Build the dashboard at `code/ui/` as a **thin HTTP client**
over the FastAPI service. Sidebar filter bar drives six views (geo,
category, trend+forecast, gap, narrate, ask). API base URL from env. No
DuckDB, no LLM, no business logic in this process. CI tests mock
requests; no live server needed.

**Files added (under `code/ui/`):**

- `config.py`     `API_BASE_URL` (default `http://localhost:8000`) +
                  `REQUEST_TIMEOUT_SECONDS` from env.
- `api_client.py` One typed wrapper per endpoint via `requests`. Drops
                  `None`-valued filters before issuing the call (server
                  only sees what the user picked). Raises `APIError`
                  on network failure / non-2xx so views render a
                  friendly message instead of a stack trace.
- `views.py`      Six view renderers + helpers (`_filters_for` picks
                  only the keys an endpoint accepts; `_rows_or_empty`
                  shapes the API rows into a DataFrame; `_api_error`
                  is the one place errors land in the UI).
- `app.py`        Streamlit entry. Sets page config, runs `/health` at
                  startup (friendly stop on failure), sidebar filter
                  bar, six tabs. Includes a `sys.path` fixup so
                  `streamlit run code/ui/app.py` works without
                  `pip install -e .`.
- `__init__.py`   Re-exports the public surface for the test suite.

**View → endpoint mapping:**

| Tab                  | Endpoint(s)                                            |
|----------------------|--------------------------------------------------------|
| Geo                  | `GET /sales/by-geo`                                    |
| Category             | `GET /sales/by-category`                               |
| Trend + Forecast     | `GET /sales/by-category` + `GET /forecast` (champion)  |
| Sell-in vs Sell-out  | `GET /sales/gap`                                       |
| Narrate              | `POST /insights/narrate`                               |
| Ask                  | `POST /insights/ask`                                   |

**Filter propagation example.** Toggling the sidebar `metric_type` radio
from `sell_in` to `sell_out` triggers a Streamlit rerun. Each view
rebuilds its filter subset via `_filters_for(["metric_type", …],
sidebar_filters)`, calls its API endpoint with the new `metric_type`
parameter, gets fresh rows, redraws its Plotly chart. No caching layer
sits between widget and request — the API is the source of truth and
the WHERE clauses there honour the new filter on the same DuckDB query.

**Tests (16 new in `code/tests/test_ui.py`, no server needed):**

- module import smoke (catches syntax / import-graph regressions).
- `_drop_none` strips `None` + empty strings.
- Per-endpoint URL + params assertions for `sales_by_geo`,
  `sales_by_category`, `sales_yoy`, `sales_gap`, `forecast`, `health`.
- POST envelopes: `narrate` posts `{"filters": …}`; `ask` posts
  `{"question": …}`.
- Error handling: `ConnectionError`, `HTTPError`, `Timeout` all raise
  `APIError` with the path in the message — no stack trace leaks to
  the UI.
- View helpers: `_filters_for` picks only requested keys + drops None;
  `_rows_or_empty` handles empty + populated cases.

All `requests` calls are patched via `unittest.mock.patch(
"ui.api_client.requests.get|post")` — no real HTTP, no live server, no
new test deps.

**Files updated:**

- `requirements.txt` — added `requests==2.32.3` (Streamlit + the UI
  client both use it).
- `docs/design/design-doc.md` — new §14 'UI' covering the six views,
  the endpoint mapping, the same-months YoY guard against partial
  calendar years, the graceful API-down path, and the test strategy.
  Ops + Extension-points renumbered to §15, §16.
- `docs/adr/0003-intelligence-api-ui.md` — new 'UI implementation
  note (2026-06-23)' confirming the architecture matches the ADR:
  thin client, all numbers via API, mocked-requests CI tests.
- `README.md` — quickstart adds `streamlit run code/ui/app.py` after
  the API line and notes the upcoming docker-compose. Test count
  bumped from 129 to 145.

**Test result:** `pytest` — `145 passed in 43.20s` (was 129; added 16
UI tests).

**Boot sequence (manually verified):**

```
# Terminal A
uvicorn api.app:app --host 0.0.0.0 --port 8000     # → :8000/docs renders

# Terminal B
streamlit run code/ui/app.py                       # → :8501, sidebar + 6 tabs
```

Streamlit's `/health` probe at startup confirms the API is reachable;
on failure the page short-circuits with `st.error(...)` + `st.stop()`
showing the missing URL and the boot command — no stack trace.

**Git commit (this run):** see `feat(ui): Streamlit thin client over the API (geo, category, trend+forecast, gap, narrate, ask)` in `git log`.

**Notes:**

1. **`streamlit run` script path.** Streamlit runs the entry file as
   `__main__`, so relative imports (`from .views import ...`) fail.
   `app.py` uses absolute imports (`from ui import api_client, views`)
   plus a small `sys.path` insert of `code/` so the imports resolve
   whether or not the user has done `pip install -e .`. With editable
   install the path insert is a no-op.
2. **Same-months YoY chart**, not raw calendar YoY. Our generator runs
   2024-06 → 2026-05, so 2026 is 5 months of data and 2024 is 7 months;
   a naive year-over-year compare would look like a 58% drop in 2026.
   The Trend+Forecast view restricts the comparison to the months
   present in the latest year (e.g. Jan–May 2026 vs Jan–May 2025), so
   the headline reflects real growth rather than reporting-window
   noise.
3. **No data goes through Streamlit's session state across reruns**
   except for the narrate result (kept so the user doesn't lose the
   prose when they tweak a filter). All other views re-query the API
   on every interaction — simpler, and the API is fast enough.
4. **Plotly added to runtime deps in CMD-13.** Was in requirements.txt
   from CMD-03 (`plotly==5.24.1`). The UI imports `plotly.express`
   directly; no Plotly version drift since.

---

## 2026-06-23 — productionization: pipeline + docker-compose + CI image build + extension-points

**Request:** Final slice. One-command full build (`python -m pipeline`),
one-image multi-service `docker compose up`, CI builds the image,
README clone-to-running quickstart, consolidated extension-points doc.

**Files added:**

- `code/pipeline/__init__.py`, `pipeline.py`, `__main__.py` — single
  orchestrator that runs `data_gen → ingestion → transform.silver →
  transform.gold → forecasting` in order, idempotent, returns a
  per-step timing summary. CLI: `python -m pipeline [--db PATH]
  [--raw PATH] [--seed N]`.
- `docker-compose.yml` — three services on a shared `warehouse` named
  volume:
  * `pipeline` (one-shot): `python -m pipeline --db /data/...`, exits.
  * `api` (`depends_on: pipeline service_completed_successfully`):
    uvicorn on 8000, mounts `/data` **read-only**, healthcheck on
    `/health`.
  * `ui` (`depends_on: api service_healthy`): Streamlit on 8501,
    `API_BASE_URL=http://api:8000` over the compose network.
  All three reuse the same image (only `command` differs).
  `env_file: [path: .env, required: false]` so a fresh clone without
  `.env` still parses for CI; the live LLM features stay dark until
  the user adds the key.
- `docs/extension-points.md` — consolidated map of every "simple-now,
  here is the seam" choice across 9 sections: DuckDB→Spark, synthetic
  data→real feeds, static FX→daily, forecasting next-models,
  LLM provider/tool-use/caching, API auth/cache/rate-limits,
  ingestion incremental/partitioned, UI→SPA, deploy target.
- `code/tests/test_pipeline.py` — single end-to-end smoke. Runs
  `build_all()` against a tmp directory, asserts step order, asserts
  every layer (bronze/silver/gold) wrote its headline table, asserts
  the champion forecast has at least one real series.

**Files updated:**

- `Dockerfile` — fixed the `api.main:app` typo (was a CMD-03 bug;
  should be `api.app:app`); pre-creates `/app/data/{raw,bronze,silver,
  gold}` so a mounted-empty volume has the expected layout; exposes
  both 8000 and 8501 ports.
- `.github/workflows/ci.yml` — `docker` job renamed to "docker compose
  build". Validates `docker compose config --quiet`, then runs
  `docker compose build` (covers all three services in one shot, since
  they share one image). Keeps the standalone `docker/build-push-action`
  step as a redundant smoke.
- `README.md` — first section is now the docker-compose quickstart
  (three commands clone → running). Local-dev section follows with
  `python -m pipeline` added to the sequence. Test count bumped from
  145 → 146; layout diagram now lists `code/pipeline/` and
  `docs/extension-points.md`.

**Test result:** `pytest` — `146 passed in 46.17s` (was 145; added 1
pipeline test).

**`docker compose config --quiet`:** validates cleanly — proof that
the three services + shared volume + healthcheck + env-file optional
pattern are syntactically and semantically correct compose spec.

**Pipeline local run (full chain in 6.59 s):**

```
data_gen          2.97s    → 8 raw CSVs (13,922 + 729 invoice rows; 125,424 POS rows)
ingestion         1.24s    → bronze.{6 dim/POS tables} + bronze.invoices
transform.silver  1.17s    → silver.{4 dims, 2 facts, rejects} + reconciliation
transform.gold    0.58s    → gold.{fact_sales, by_geo, by_category, yoy, sellin_vs_sellout}
forecasting       0.63s    → gold.forecast (660 rows) + .forecast_metrics + .forecast_champion
                  -----
                  6.59s    end-to-end
```

**Git commit (this run):** see `chore(prod): docker-compose ...` in `git log`.

**Notes:**

1. **`env_file` is optional in docker-compose.** Without
   `required: false`, `docker compose config` fails outright on any
   host that hasn't created `.env` yet — including CI. The optional
   marker means a fresh clone runs `docker compose up` without ever
   touching `.env` (the LLM features just refuse to run with a
   friendly RuntimeError); add the key when you want the
   `/insights/*` routes to actually call OpenAI.
2. **Single-image, three-services pattern.** Pipeline / API / UI all
   share `cpg-sales-intelligence:local`. Layered pip install is built
   once, used three times. The price is that the UI container ships
   uvicorn it doesn't run and the API container ships streamlit it
   doesn't run — both negligible compared to the dep payload that
   *every* service needs (duckdb, pandas, scikit-learn, etc).
3. **Pipeline service exits 0; api/ui keep running.** Compose's
   `service_completed_successfully` (and `service_healthy` for the
   ui→api dep) is the right primitive for "build once, serve
   continuously". The pipeline is re-runnable any time:
   `docker compose run --rm pipeline`.
4. **No app logic changed.** Strictly packaging + docs + a single
   passthrough test; all 145 pre-existing tests stayed green
   throughout the slice (146th test is the new pipeline smoke).

---

## 2026-06-23 — one-command launcher (`run.py`)

**Request:** Make the project trivially runnable on any device. User
pastes their OPENAI_API_KEY and runs a single file to get the
dashboard on localhost. No Docker required.

**Files added:**

- `run.py` — cross-platform launcher at the repo root. Uses
  `sys.executable` for every subprocess so the user's active venv
  wins. Features:
  * `bootstrap_env()` copies `.env.example` → `.env` if missing;
    warns + interactively offers to paste a key if `OPENAI_API_KEY`
    is empty.
  * `--install` runs `pip install -r requirements.txt` +
    `pip install -e .`.
  * `ensure_warehouse()` builds `data/warehouse.duckdb` via
    `python -m pipeline` if missing (or `--rebuild`).
  * `start_api()` and `start_ui()` spawn uvicorn / streamlit
    subprocesses; children inherit stdout/stderr so logs stream live.
  * `wait_for_health()` polls `/health` with a 45 s budget.
  * Opens the browser at the dashboard URL unless `--no-browser`.
  * `terminate_process()` cleans up on Ctrl+C — `os.killpg(SIGTERM)`
    on POSIX, `CTRL_BREAK_EVENT` on Windows; both with a 10 s grace
    then `kill()`.
  * `check_required_modules()` fails fast + friendly (prints the
    missing package + tells the user to run `python run.py --install`).
  * Flags: `--install`, `--rebuild`, `--no-browser`, `--api-port`,
    `--ui-port`.
- `code/tests/test_run_launcher.py` — 22 unit tests. No server is
  started. Coverage: URL builders (`health_url`, `ui_url`); argparse
  defaults + every flag; `.env` read / write / replace-existing /
  append-when-missing / empty-value handling; `bootstrap_env`
  copies-from-example / creates-empty-when-no-example /
  noop-when-key-set / writes-pasted-key-interactively /
  returns-false-when-user-skips; `check_required_modules`
  passes-when-present / exits-friendly-when-missing;
  `start_api` / `start_ui` build correct subprocess commands + env
  (PYTHONPATH, API_BASE_URL); `wait_for_health` returns
  true-on-200 / false-on-persistent-failure (mocked
  `urllib.request.urlopen`).

**Files updated:**

- `README.md` — new top section "Quickstart (one command, no Docker)"
  showing the three-line first-run / repeat-run / key-paste flow.
  Docker quickstart and the manual local-dev path stay below it.
  Test count bumped from 146 → 168. Layout diagram now lists `run.py`
  at the top.

**Test result:** `pytest` — `168 passed in 48.09 s` (was 146; added 22
launcher tests).

**Launcher smoke — no servers started:**

The test file imports `run.py` directly (after adding the repo root
to `sys.path` since `run.py` lives above the `code/` pythonpath
configured in `pyproject.toml`). Every subprocess interaction is
mocked via `unittest.mock.MagicMock` passed as the `popen=` parameter
on `start_api` / `start_ui`; the health-check probe is mocked via
`@patch("run.urllib.request.urlopen")`. No uvicorn, no streamlit, no
network — runs in 2.15 s in isolation.

**Git commit (this run):** see `feat(deploy): one-command run.py launcher + quickstart README` in `git log`.

**Notes:**

1. **Helpers take Path / Popen / input_fn parameters.** Every helper
   that touches the filesystem, subprocess, or stdin accepts a
   parameter override (`env_file=`, `popen=`, `input_fn=`). That's the
   single reason 22 unit tests can cover the full launcher without a
   single side effect.
2. **`bootstrap_env(interactive=sys.stdin.isatty())`** at the call
   site. In CI / non-tty contexts the interactive paste prompt is
   suppressed (a `SystemExit` from `input()` would otherwise break a
   piped run).
3. **`_popen_kwargs()` is the cross-platform seam.** On Windows we
   open subprocesses with `CREATE_NEW_PROCESS_GROUP`; on POSIX we use
   `preexec_fn=os.setsid`. Either way `terminate_process` can send a
   single signal that takes the whole tree down cleanly.

---

## 2026-06-24 — Gemini provider + single-screen UI + friendly LLM errors

**Request:** Wrap up open changes and push to `main`.

**Files changed:**

- `code/insights/client.py` — multi-provider LLM seam. Picks Gemini when
  `GEMINI_API_KEY` is set (via Google's OpenAI-compatible endpoint at
  `generativelanguage.googleapis.com/v1beta/openai/`, default model
  `gemini-flash-lite-latest`), falls back to OpenAI when only
  `OPENAI_API_KEY` is set. No new SDK — the existing `openai` client
  speaks both. `DEFAULT_MODEL` retained for back-compat.
- `code/api/routes_insights.py` — `/insights/narrate` and `/insights/ask`
  now translate upstream LLM failures (quota, auth, rate limit,
  connection) into one-line user-facing strings naming the active
  provider and its billing URL. Narration still returns deterministic
  `numbers_used` even when the LLM call fails — the prose half degrades,
  the numeric half stays.
- `code/ui/app.py` — single-screen layout. Filter bar moved from the
  sidebar into a sticky bordered container at the top of the page
  (Streamlit `:has()` CSS finds the container via an invisible marker so
  it survives Streamlit's CSS-class churn). Tabs removed; sections
  stacked top-to-bottom. Sensible defaults so every section renders on
  first paint.
- `code/ui/views.py` — drop the per-view `st.subheader(...)` calls; the
  headings now live in `app.py` so the single-screen layout owns
  section ordering.
- `code/tests/test_insights.py` — the two "missing key" tests now
  `delenv` both `OPENAI_API_KEY` and `GEMINI_API_KEY` (previously only
  `OPENAI_API_KEY`, which let the test silently pass-through when the
  developer had `GEMINI_API_KEY` set in their shell).

**Test result:** `pytest` — `168 passed in 46.46s`. `ruff check code` clean.

**Git commit (this run):** see `feat(insights,ui): Gemini provider + single-screen UI + friendly LLM error surfacing` in `git log`.
