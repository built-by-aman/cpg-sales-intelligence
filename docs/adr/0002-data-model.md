# ADR 0002 — Data model: sell-in and sell-out on conformed dimensions

**Status:** Accepted · 2026-06-22

## Context

A CPG manufacturer has two materially different sales perspectives:

- **Sell-in** = invoices the manufacturer issues to retailers. Recorded at
  invoice-line grain. This is what we **shipped**.
- **Sell-out** = point-of-sale data from retailers showing units the consumer
  actually purchased ("third-party sold"). Typically aggregated to
  store × SKU × week.

A skeleton that only models one perspective hides the most interesting
business question — the gap between shipped and sold-through — and forces the
dashboard to lie about what "sales" means.

## Decision

Model **both** facts on a shared set of conformed dimensions, and expose
them separately in the UI with a perspective toggle.

### Conformed dimensions

- `dim_product`  — sku, brand, category, sub-category, pack size.
- `dim_store`    — store id, retailer, region, geo hierarchy.
- `dim_date`     — calendar with week / month / quarter / year, fiscal flags.
- `dim_customer` — retailer / chain hierarchy.

### Facts

- `fact_sell_in`  — line grain `(invoice_id, line_no)`. Measures: units,
  gross revenue, discounts, net revenue.
- `fact_sell_out` — grain `(store_id, product_id, week_date_id)`. Measures:
  units sold, revenue, `on_promo` flag.

### Gold marts

- `gold_fact_sales`        — long-format view tagging rows as `sell_in` or
                             `sell_out`, for symmetric queries.
- `gold_sales_by_geo`      — both perspectives, aggregated by region / period.
- `gold_sales_by_category` — both perspectives, aggregated by category / period.
- `gold_sales_yoy`         — prior-year comparison for both perspectives.
- `gold_sellin_vs_sellout` — gap view (shipped vs sold-through) with an
                             inventory-implication signal.

## Consequences

- The dashboard tells the truth: "sales" is no longer ambiguous, and the gap
  view exposes the most actionable insight (channel depletion vs build-up).
- Conformed dimensions mean a single filter (e.g. region, category) applies
  to both facts consistently.
- More data to generate and conform than a single-fact toy. Worth it — the
  forecasting and LLM layers are far more interesting against two facts.

## Silver (2026-06-22)

The cleaning layer materialises typed/conformed facts + dims under
`silver.*` in `data/warehouse.duckdb`. The data model holds the same shape
as recorded above, with one addition: `silver.dim_product` carries an
`UNKNOWN` member whose `list_price` is the AVG of all known list prices, so
orphan-SKU rows can be priced (with `price_imputed = true` and
`sku_unknown = true` to keep the data-quality flags honest).

FX is a deliberate simplification at silver: a single time-invariant
`EUR → USD = 1.0870` is applied to land every monetary measure in USD.
Real FX fluctuates daily; the extension point — replacing the constant with
a `silver.dim_fx_daily` joined on `invoice_date` — is recorded in the
design doc §9 and remains an open ADR-candidate. The current rule preserves
`currency_orig` on every fact row so any future re-statement can be reproduced.

Non-destructive cleaning: every row removed from a bronze table lands in
`silver.rejects` with a reason and a JSON payload. Counts reconcile exactly:
`bronze.invoices == silver.fact_sell_in + silver.rejects` (filtered to
invoice source).

## Gold (2026-06-23)

Five marts under `gold.*` in `data/warehouse.duckdb`, all built by joining
silver to its dims:

- `gold.fact_sales` — denormalised sell-in at line grain (every dim
  attribute flattened in for ad-hoc drill-down).
- `gold.sales_by_geo` and `gold.sales_by_category` — `(metric_type, …,
  year, month)` rollups carrying **both** `sell_in` and `sell_out` under
  one `metric_type ∈ {sell_in, sell_out}` axis. The dashboard's
  perspective toggle is a SQL filter, not a different mart.
- `gold.sales_yoy` — `(metric_type, state, year)` with prior-year revenue
  via `LAG` and a `yoy_pct` ratio (NULL for the earliest year).
- `gold.sellin_vs_sellout` — `(region, year, month)` with `sell_in_units`,
  `sell_out_units`, `gap_units`, `ratio`. The cumulative ratio sits near
  the conservation target while monthly ratios swing both ways — the
  inventory-timing signal first surfaced by the generator fix in CMD-05.

**Reconciliation contract.** Gold invents no numbers. Tests assert exact
equality of revenue + unit totals between each silver fact and the
corresponding `metric_type` slice of the gold marts — both for
`sales_by_geo` and for `sales_by_category`. Returns flow through naturally
in `sell_in` (negative `revenue_usd`); aggregates are net.

## Implementation status (2026-06-22)

The synthetic generator (`code/data_gen/`) materialises both facts as raw
files under `data/raw/`:

- `invoices_pos_a.csv` — sell-in main file, canonical column names.
- `invoices_pos_b.csv` — sell-in **subset** (a single EUR-billed distributor's
  invoices), with **drifted** column names (`inv_no, date, cust_id, store,
  item_sku, qty, price, curr, channel`). Mirrors a separate POS system in
  the real world that exports the same data with its own schema.
- `pos_sellout.csv` — sell-out at `(store_id, sku, week_start)` grain with
  Mondays as the week anchor.

Both facts are driven by the same demand model (see design doc §7) — same
seasonality, region popularity, yearly trend, promo lift, and customer-type
weight. The POS series adds a 1–3 week per-store inventory lag, a trailing
3-week smoothing, modest weekly noise, and a global scale pinning cumulative
sell-out at ~95–100% of cumulative NET sell-in over the 24-month window.

This makes `gold_sellin_vs_sellout` an **inventory-timing** view, not a
coverage factor: at window level units roughly conserve (you cannot ship 100
units and have only 50 sold through over two years without building a
warehouse), but week-to-week the ratio swings above and below 1.0 as channel
inventory builds up after each invoice arrives and depletes through consumer
demand. That fluctuation is the channel-depletion-vs-build-up signal the
dashboard is meant to surface.

The conformed dimensions and clean state→region lookup (`region_ref.csv`)
are also generated; the `store_region.csv` state column carries deliberate
dirty variants (`California` / `calif.` / `Calif`) that the silver-layer
transform will clean by joining to `region_ref`.

## Extension points

- Add `fact_inventory` (retailer-reported on-hand) to refine the gap signal.
- Add `dim_promotion` to model trade-spend impact.
- Add `fact_returns` to net out reverse logistics from sell-in.
