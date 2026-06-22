"""Acceptance tests for the synthetic generator.

Covers: file presence + schema, baked-in quality issues, weekly POS grain,
~24-month span, and determinism under a fixed seed.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from data_gen import generate_all
from data_gen.invoices import POS_A_COLUMNS, POS_B_COLUMNS
from data_gen.pos import POS_SELLOUT_COLUMNS

# ---------------------------------------------------------------- files exist

DIM_FILES = {
    "product_master.csv":  ["sku", "category", "sub_category", "brand",
                            "package_size", "list_price", "launch_date"],
    "customer_master.csv": ["customer_id", "name", "customer_type", "channel"],
    "store_region.csv":    ["store_id", "customer_id", "store_name",
                            "state", "region", "demographic_tier"],
    "region_ref.csv":      ["state", "region", "population_tier"],
    "promo_calendar.csv":  ["sku_or_category", "region",
                            "promo_start", "promo_end", "discount_pct"],
}


@pytest.mark.parametrize("filename,expected_columns", list(DIM_FILES.items()))
def test_dimension_files_have_expected_columns(raw_dir: Path, filename, expected_columns):
    path = raw_dir / filename
    assert path.exists(), f"missing {filename}"
    df = pd.read_csv(path)
    assert list(df.columns) == expected_columns
    assert len(df) > 0


def test_invoices_pos_a_schema(raw_dir: Path, pos_a: pd.DataFrame):
    assert (raw_dir / "invoices_pos_a.csv").exists()
    assert list(pos_a.columns) == POS_A_COLUMNS
    assert len(pos_a) > 1000


def test_invoices_pos_b_schema_is_drifted(raw_dir: Path, pos_b: pd.DataFrame):
    assert (raw_dir / "invoices_pos_b.csv").exists()
    assert list(pos_b.columns) == POS_B_COLUMNS
    # Drift means the canonical names from pos_a must NOT appear in pos_b.
    for renamed in ("invoice_id", "invoice_date", "customer_id",
                    "store_id", "sku", "quantity", "unit_price", "currency"):
        assert renamed not in pos_b.columns
    assert len(pos_b) > 100


def test_pos_sellout_schema(raw_dir: Path, pos_sellout: pd.DataFrame):
    assert (raw_dir / "pos_sellout.csv").exists()
    assert list(pos_sellout.columns) == POS_SELLOUT_COLUMNS
    assert len(pos_sellout) > 10_000


# ---------------------------------------------------------------- quality issues

def test_invoices_have_nulls_in_price_and_quantity(pos_a: pd.DataFrame):
    assert pos_a["unit_price"].isna().sum() > 0, "expected null unit_price rows"
    has_null_qty = pos_a["quantity"].isna().sum() > 0
    has_zero_qty = (pos_a["quantity"] == 0).sum() > 0
    assert has_null_qty and has_zero_qty, "expected both null and zero quantities"


def test_invoices_contain_duplicate_lines(pos_a: pd.DataFrame, pos_b: pd.DataFrame):
    # Re-unify pos_b column names so dedup logic matches pos_a.
    pos_b_normalized = pos_b.rename(columns={
        "inv_no": "invoice_id", "date": "invoice_date", "cust_id": "customer_id",
        "store": "store_id", "item_sku": "sku", "qty": "quantity",
        "price": "unit_price", "curr": "currency",
    })
    combined = pd.concat([pos_a, pos_b_normalized], ignore_index=True)
    assert combined.duplicated().sum() > 0, "expected duplicate invoice lines"


def test_invoices_have_both_currencies(pos_a: pd.DataFrame, pos_b: pd.DataFrame):
    currencies = set(pos_a["currency"].dropna().unique().tolist())
    currencies |= set(pos_b["curr"].dropna().unique().tolist())
    assert "USD" in currencies and "EUR" in currencies


def test_invoices_have_at_least_one_return(pos_a: pd.DataFrame, pos_b: pd.DataFrame):
    n_neg = (pos_a["quantity"] < 0).sum() + (pos_b["qty"] < 0).sum()
    assert n_neg >= 1, f"expected >=1 negative-quantity return, got {n_neg}"


def test_invoices_have_mixed_date_formats(pos_a: pd.DataFrame):
    dates = pos_a["invoice_date"].dropna().astype(str)
    has_dash = dates.str.contains(r"^\d{4}-\d{2}-\d{2}$", regex=True).any()
    has_slash = dates.str.contains(r"^\d{2}/\d{2}/\d{4}$", regex=True).any()
    has_dot = dates.str.contains(r"^\d{2}\.\d{2}\.\d{4}$", regex=True).any()
    assert has_dash and has_slash and has_dot, "expected mixed date formats"


def test_invoices_have_orphan_skus(raw_dir: Path, pos_a: pd.DataFrame):
    product_skus = set(pd.read_csv(raw_dir / "product_master.csv")["sku"])
    invoice_skus = set(pos_a["sku"].dropna().unique())
    orphans = invoice_skus - product_skus
    assert len(orphans) > 0, f"expected orphan SKUs, got none. inv={invoice_skus}"


def test_store_region_has_inconsistent_state_formats(raw_dir: Path):
    sr = pd.read_csv(raw_dir / "store_region.csv")
    states = set(sr["state"].unique().tolist())
    # Clean form 'CA' should appear plus at least one dirty variant somewhere.
    dirty_markers = {"California", "calif.", "Calif",
                     "New York", "N.Y.", "Texas", "tex.", "Florida", "Fla."}
    assert states & dirty_markers, f"expected dirty state variants, got {states}"


# ---------------------------------------------------------------- temporal shape

def _iso_dates_only(series: pd.Series) -> pd.Series:
    """Return parsed datetimes for the unambiguous ISO-formatted subset.

    Mixed slash formats are intentionally ambiguous (DD/MM vs MM/DD), so we
    measure the temporal span using only the ISO-formatted rows (~60% of
    invoice rows). They are sufficient to verify the ~24-month window.
    """
    s = series.dropna().astype(str)
    iso_mask = s.str.fullmatch(r"\d{4}-\d{2}-\d{2}")
    return pd.to_datetime(s[iso_mask], format="%Y-%m-%d")


def test_invoices_span_about_24_months(pos_a: pd.DataFrame, pos_b: pd.DataFrame):
    dates_a = _iso_dates_only(pos_a["invoice_date"])
    dates_b = _iso_dates_only(pos_b["date"])
    all_dates = pd.concat([dates_a, dates_b])
    assert len(all_dates) > 1000, "expected a sizeable ISO-format subset"
    span_days = (all_dates.max() - all_dates.min()).days
    assert 22 * 30 <= span_days <= 26 * 30, f"span = {span_days} days"


def test_pos_is_weekly_grain_with_monday_starts(pos_sellout: pd.DataFrame):
    weeks = pd.to_datetime(pos_sellout["week_start"].unique())
    weekdays = {d.weekday() for d in weeks}
    assert weekdays == {0}, f"expected only Mondays, got weekdays={weekdays}"
    span_days = (weeks.max() - weeks.min()).days
    # 24 months ≈ 104 weeks → ~720 days between first and last Monday.
    assert 22 * 30 <= span_days <= 26 * 30, f"week span = {span_days} days"
    # Adjacent unique Mondays differ by 7 days exactly.
    sorted_weeks = sorted(weeks)
    diffs = {(b - a).days for a, b in zip(sorted_weeks, sorted_weeks[1:])}
    assert diffs == {7}, f"expected uniform 7-day spacing, got {diffs}"


# ---------------------------------------------------------------- conservation

def test_cumulative_pos_conserves_against_net_sellin(
    pos_a: pd.DataFrame,
    pos_b: pd.DataFrame,
    pos_sellout: pd.DataFrame,
):
    """Cumulative sell-out should approximately match cumulative NET sell-in.

    The window-level ratio pins the two facts as the SAME underlying demand.
    Weekly ratios are intentionally allowed to swing above and below 1.0 —
    that swing is the channel inventory-timing signal `gold_sellin_vs_sellout`
    is meant to surface.
    """
    net_sellin = (
        pos_a["quantity"].dropna().sum()
        + pos_b["qty"].dropna().sum()
    )
    cum_pos = pos_sellout["units_sold"].dropna().sum()
    ratio = cum_pos / net_sellin
    assert 0.85 <= ratio <= 1.05, (
        f"cumulative POS / net sell-in = {ratio:.3f}, "
        f"expected window-level conservation in [0.85, 1.05]"
    )


# ---------------------------------------------------------------- determinism

def test_same_seed_yields_identical_row_counts(tmp_path: Path):
    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    c1 = generate_all(output_dir=out1, seed=42)
    c2 = generate_all(output_dir=out2, seed=42)
    assert c1 == c2, f"row counts diverged: {c1} vs {c2}"


def test_different_seed_changes_row_counts(tmp_path: Path):
    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    c1 = generate_all(output_dir=out1, seed=1)
    c2 = generate_all(output_dir=out2, seed=2)
    assert c1["invoices_pos_a"] != c2["invoices_pos_a"] \
        or c1["pos_sellout"] != c2["pos_sellout"]
