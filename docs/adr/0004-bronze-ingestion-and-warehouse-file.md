# ADR 0004 — Single-file warehouse and bronze ingestion rules

**Status:** Accepted · 2026-06-22

## Context

CMD-04 produced the raw CSVs under `data/raw/`. We now need a persistent
analytical store the rest of the system (transform → silver/gold,
forecasting, LLM, API) can read from uniformly. Two design questions need
answering up front:

1. **How is the lakehouse physically laid out** in the local stand-in for
   Databricks?
2. **What exactly is "bronze"** — what survives the load, what does not?

A loose answer to (2) tends to drift cleaning into bronze ("we'll just parse
the dates while we're loading"), which removes the silver layer's reason to
exist and hides the dirt the transform layer is meant to handle. So the rule
needs to be specific and enforced by tests.

## Decision

### One DuckDB file with three schemas

The lakehouse is a single DuckDB file: `data/warehouse.duckdb` (gitignored).
Inside it, three schemas:

- `bronze` — raw landings, populated by `code/ingestion/`.
- `silver` — conformed dims + facts, populated by `code/transform/` (later).
- `gold`   — analytics marts, populated by `code/transform/` (later).

One file means: one connection, one backup target, one artefact to ship in
CI / Docker, no cross-file joins to worry about. It is the smallest
representation of a medallion stack that still preserves the layering. The
choice is reversible — see *Extension points*.

### Bronze rule (strict)

A bronze table is a **faithful 1:1 copy of source + load metadata**. The
loader:

- Loads every column as `VARCHAR` via `read_csv_auto(path, all_varchar=True)`
  so messy values (mixed date formats, dual currency, free-text states)
  survive intact.
- Adds three metadata columns to every table: `_source_file`, `_loaded_at`,
  `_ingest_run_id` (UUID4 stamped once per build call).
- Does **NOT** clean, dedup, parse dates, normalise states, or convert
  currency. Any such work belongs in silver.

The single allowed schema operation is reconciling **column drift** when the
same logical entity arrives under different names. `invoices_pos_b.csv`
ships with renamed columns (`inv_no`, `date`, `cust_id`, `store`,
`item_sku`, `qty`, `price`, `curr`, `channel`); the loader maps those onto
the canonical `(invoice_id, invoice_date, customer_id, store_id, sku,
quantity, unit_price, currency, channel)` set so the union into
`bronze.invoices` is sane. **Values still pass through unchanged.**

### Idempotent rebuild

`build_bronze()` drops and recreates the `bronze` schema on every call.
Reruns on the same raw inputs are deterministic at row-count level. There
is no incremental loader at this scale; we'd add one when raw volumes grow
beyond the seconds-to-rebuild range.

## Consequences

- The silver layer has a clear reason to exist: it owns every cleaning
  decision (date parsing, FX conversion, state normalisation, dedup,
  orphan-SKU handling). When a cleaning decision changes, only silver code
  changes — bronze stays still.
- Bugs in cleaning are debuggable against a stable reference: bronze always
  matches raw, so any divergence in silver is silver's fault.
- The `bronze.invoices` union with source tagging means downstream queries
  can answer "where did this row come from?" trivially via `_source_file`.
- Tests assert that bronze preserves the raw null and duplicate counts
  exactly — accidental cleaning will fail CI.
- The single-file warehouse keeps day-one operations simple. The cost is
  that we cannot easily parallelise reads across machines — irrelevant for
  the local scale, problematic only if we go past a few GB.

## Extension points

- **Storage engine:** swap DuckDB for Spark + Delta Lake (or DuckDB + Iceberg
  via the upcoming extensions). Only `ingestion/` and `transform/` need to
  learn the new engine; the schema contract stays.
- **Incremental loads:** add a `_source_mtime` column and a watermark when
  raw volumes grow.
- **Schema enforcement:** add an explicit DDL contract per bronze table
  rather than letting `read_csv_auto` infer the column list, when sources
  start arriving from external systems we don't control.
- **Auth:** none today — a single-file local DB. Network exposure is a
  later ADR concern.
