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
