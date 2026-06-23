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
