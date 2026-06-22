"""Demand model: seasonality × region popularity × yearly trend × promo × noise.

Both sell-in and sell-out draw from this same model so the two facts are
related but differ in noise and grain — the realistic gap.
"""

from __future__ import annotations

import math
from datetime import date

import pandas as pd

REGION_POPULARITY = {
    "North":   1.20,
    "South":   1.00,
    "East":    0.90,
    "West":    1.30,
    "Central": 0.70,
}

CUSTOMER_TYPE_WEIGHT = {
    "distributor":   5.0,   # warehouse-scale orders
    "modern_trade":  2.0,
    "general_trade": 1.0,
    "ecom":          1.5,
}

# 8% YoY growth.
YOY_GROWTH = 1.08


def monthly_factor(month: int, category: str) -> float:
    """Category-specific monthly seasonality multiplier (~0.6 .. ~1.7)."""
    if category == "Beverages":
        return 1.0 + 0.40 * math.sin(2 * math.pi * (month - 3) / 12)
    if category == "Snacks":
        s = 1.0 + 0.25 * math.sin(2 * math.pi * (month - 3) / 12)
        if month == 12:
            s *= 1.30
        return s
    if category == "PersonalCare":
        return 1.0 + 0.08 * math.sin(2 * math.pi * (month - 3) / 12)
    if category == "Dairy":
        return 1.0 + 0.15 * math.cos(2 * math.pi * (month - 1) / 12)
    if category == "Confectionery":
        peaks = {2: 1.5, 10: 1.6, 12: 1.7}
        return peaks.get(month, 0.90)
    return 1.0


def yearly_trend(dt: date, base_year: int) -> float:
    years = (dt.year - base_year) + (dt.month - 1) / 12
    return YOY_GROWTH ** years


def build_promo_index(promo_df: pd.DataFrame) -> dict:
    """{(target, region): [(start, end, discount_pct), ...]}."""
    idx: dict = {}
    for row in promo_df.itertuples(index=False):
        key = (row.sku_or_category, row.region)
        idx.setdefault(key, []).append(
            (date.fromisoformat(row.promo_start),
             date.fromisoformat(row.promo_end),
             float(row.discount_pct))
        )
    return idx


def promo_lift(sku: str, category: str, region: str, dt: date, idx: dict) -> float:
    """Multiplier when a promo applies. A promo lifts demand by `1 + 1.5 * discount`."""
    lift = 1.0
    for key in ((sku, region), (sku, "ALL"), (category, region), (category, "ALL")):
        for start, end, disc in idx.get(key, ()):
            if start <= dt <= end:
                cand = 1.0 + 1.5 * disc
                if cand > lift:
                    lift = cand
    return lift
