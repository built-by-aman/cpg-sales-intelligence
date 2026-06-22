"""Generator configuration: dates, scale, quality knobs, paths."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

# repo_root/code/data_gen/config.py → repo_root
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_RAW = REPO_ROOT / "data" / "raw"


@dataclass(frozen=True)
class GenConfig:
    """All knobs in one place. Frozen so accidental mutation breaks loudly."""

    seed: int = 20260622

    # 24 months ending on the first of `end_month` (inclusive of the month).
    # With end_month = 2026-05-01 and n_months = 24, the window is
    # 2024-06-01 … 2026-05-31.
    end_month: date = field(default_factory=lambda: date(2026, 5, 1))
    n_months: int = 24

    # Quality knobs (rates are relative to invoice row count).
    return_rate: float = 0.03
    dup_rate: float = 0.02
    null_price_rate: float = 0.05
    null_qty_rate: float = 0.03
    orphan_rate: float = 0.005

    # Mixed date format weights for invoice_date dirtying.
    date_format_weights: tuple = (
        ("%Y-%m-%d", 0.60),
        ("%m/%d/%Y", 0.20),
        ("%d/%m/%Y", 0.15),
        ("%d.%m.%Y", 0.05),
    )

    # The customer whose invoices are routed to pos_b with drifted columns.
    pos_b_customer_id: str = "CUST-0103"  # EuroMart Holdings (EUR distributor)

    # Sell-out shaping. POS is derived from the same demand as sell-in, then
    # shaped via a per-store inventory lag, a trailing moving-average smooth,
    # modest weekly noise, and a global scale so cumulative POS lands at
    # `[lo, hi]` × cumulative NET sell-in over the window. The gap is then
    # a fluctuating inventory-timing signal, not a coverage factor.
    pos_target_ratio_lo: float = 0.95
    pos_target_ratio_hi: float = 1.00
    pos_lag_weeks_min: int = 1
    pos_lag_weeks_max: int = 3  # inclusive
    pos_smooth_weeks: int = 3
    pos_noise_sigma: float = 0.25

    def with_overrides(self, **kw) -> GenConfig:
        return replace(self, **kw)
