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

## Extension points

- Add `fact_inventory` (retailer-reported on-hand) to refine the gap signal.
- Add `dim_promotion` to model trade-spend impact.
- Add `fact_returns` to net out reverse logistics from sell-in.
