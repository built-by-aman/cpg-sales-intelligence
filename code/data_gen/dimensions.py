"""Conformed dimensions written to data/raw as CSVs."""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from .config import GenConfig

# 5 categories × 4 sub-categories = 20 SKUs (one brand per slot, cycled).
CATALOG = [
    ("Beverages",     "Cola",        "AlphaCo"),
    ("Beverages",     "Juice",       "BettaBrand"),
    ("Beverages",     "Water",       "GammaGoods"),
    ("Beverages",     "Tea",         "DeltaDelights"),
    ("Snacks",        "Chips",       "AlphaCo"),
    ("Snacks",        "Biscuits",    "BettaBrand"),
    ("Snacks",        "Crackers",    "GammaGoods"),
    ("Snacks",        "Nuts",        "DeltaDelights"),
    ("PersonalCare",  "Shampoo",     "AlphaCo"),
    ("PersonalCare",  "Soap",        "BettaBrand"),
    ("PersonalCare",  "Toothpaste",  "GammaGoods"),
    ("PersonalCare",  "Deodorant",   "DeltaDelights"),
    ("Dairy",         "Milk",        "AlphaCo"),
    ("Dairy",         "Yogurt",      "BettaBrand"),
    ("Dairy",         "Cheese",      "GammaGoods"),
    ("Dairy",         "Butter",      "DeltaDelights"),
    ("Confectionery", "Chocolate",   "AlphaCo"),
    ("Confectionery", "Candy",       "BettaBrand"),
    ("Confectionery", "Gum",         "GammaGoods"),
    ("Confectionery", "Mints",       "DeltaDelights"),
]

# (state, region, population_tier) — region_ref is the CLEAN lookup.
STATES = [
    ("NY", "North",   "tier1"),
    ("MA", "North",   "tier1"),
    ("IL", "North",   "tier1"),
    ("TX", "South",   "tier1"),
    ("FL", "South",   "tier1"),
    ("GA", "South",   "tier2"),
    ("VA", "East",    "tier2"),
    ("NC", "East",    "tier2"),
    ("PA", "East",    "tier1"),
    ("CA", "West",    "tier1"),
    ("WA", "West",    "tier2"),
    ("OR", "West",    "tier3"),
    ("OH", "Central", "tier2"),
    ("MI", "Central", "tier2"),
    ("MO", "Central", "tier3"),
]
REGIONS = ["North", "South", "East", "West", "Central"]

# Dirty variants applied to ~30% of store_region rows for a few states.
STATE_DIRTY_VARIANTS = {
    "CA": ["California", "calif.", "Calif"],
    "NY": ["New York", "N.Y."],
    "TX": ["Texas", "tex."],
    "FL": ["Florida", "Fla."],
}

# (name, customer_type, channel, billing_currency). The currency is used by
# the generator but is NOT a customer_master column per the data model.
CUSTOMERS = [
    ("MetroDist Co",       "distributor",   "distributor", "USD"),
    ("PrimeWholesale",     "distributor",   "distributor", "USD"),
    ("EuroMart Holdings",  "distributor",   "distributor", "EUR"),  # → pos_b
    ("PacificDist",        "distributor",   "distributor", "USD"),
    ("SuperFresh Markets", "modern_trade",  "retail",      "USD"),
    ("Valuemart Chain",    "modern_trade",  "retail",      "USD"),
    ("CityGrocer Group",   "modern_trade",  "retail",      "USD"),
    ("HometownStores",     "modern_trade",  "retail",      "USD"),
    ("BigBox Retailers",   "modern_trade",  "retail",      "USD"),
    ("CornerStop LLC",     "general_trade", "retail",      "USD"),
    ("MomNPop Stores",     "general_trade", "retail",      "USD"),
    ("LocalMart Group",    "general_trade", "retail",      "USD"),
    ("ShopOnline Inc",     "ecom",          "online",      "USD"),
    ("EuroShop Online",    "ecom",          "online",      "EUR"),
]
STORES_PER_TYPE = {"distributor": 3, "modern_trade": 6, "general_trade": 4, "ecom": 3}


def make_product_master(cfg: GenConfig, rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    pkg_sizes = ["250ml", "500ml", "1L", "100g", "200g", "500g"]
    for i, (cat, sub, brand) in enumerate(CATALOG, start=1):
        sku = f"SKU-{1000 + i:04d}"
        pkg = pkg_sizes[int(rng.integers(0, len(pkg_sizes)))]
        list_price = round(float(rng.uniform(1.50, 12.00)), 2)
        days_back = int(rng.integers(180, 1800))
        launch = cfg.end_month - timedelta(days=days_back)
        rows.append({
            "sku": sku,
            "category": cat,
            "sub_category": sub,
            "brand": brand,
            "package_size": pkg,
            "list_price": list_price,
            "launch_date": launch.isoformat(),
        })
    return pd.DataFrame(rows)


def make_region_ref() -> pd.DataFrame:
    return pd.DataFrame(STATES, columns=["state", "region", "population_tier"])


def make_customer_master() -> tuple[pd.DataFrame, dict[str, str]]:
    """Return (df, customer_id → currency lookup)."""
    rows = []
    currencies: dict[str, str] = {}
    for i, (name, ctype, channel, cur) in enumerate(CUSTOMERS, start=1):
        cid = f"CUST-{100 + i:04d}"
        rows.append({
            "customer_id": cid,
            "name": name,
            "customer_type": ctype,
            "channel": channel,
        })
        currencies[cid] = cur
    return pd.DataFrame(rows), currencies


def make_store_region(
    cfg: GenConfig, customer_df: pd.DataFrame, rng: np.random.Generator
) -> pd.DataFrame:
    rows = []
    store_idx = 1
    for cust in customer_df.itertuples(index=False):
        n_stores = STORES_PER_TYPE[cust.customer_type]
        for j in range(n_stores):
            state, region, tier = STATES[int(rng.integers(0, len(STATES)))]
            # Dirty the state for a few canonical states ~30% of the time.
            if state in STATE_DIRTY_VARIANTS and rng.random() < 0.30:
                variants = STATE_DIRTY_VARIANTS[state]
                state_out = variants[int(rng.integers(0, len(variants)))]
            else:
                state_out = state
            rows.append({
                "store_id": f"STORE-{store_idx:04d}",
                "customer_id": cust.customer_id,
                "store_name": f"{cust.name} #{j + 1}",
                "state": state_out,
                "region": region,
                "demographic_tier": tier,
            })
            store_idx += 1
    return pd.DataFrame(rows)


def make_promo_calendar(
    cfg: GenConfig, product_df: pd.DataFrame, rng: np.random.Generator
) -> pd.DataFrame:
    n_promos = 30
    region_options = REGIONS + ["ALL"]
    categories = sorted(product_df["category"].unique().tolist())
    skus = product_df["sku"].tolist()

    window_start = cfg.end_month - timedelta(days=cfg.n_months * 31)
    window_days = (cfg.end_month - window_start).days

    rows = []
    for _ in range(n_promos):
        if rng.random() < 0.45:
            target = categories[int(rng.integers(0, len(categories)))]
        else:
            target = skus[int(rng.integers(0, len(skus)))]
        region = region_options[int(rng.integers(0, len(region_options)))]
        start = window_start + timedelta(days=int(rng.integers(0, window_days - 30)))
        end = start + timedelta(days=int(rng.integers(7, 28)))
        discount = round(float(rng.uniform(0.10, 0.40)), 2)
        rows.append({
            "sku_or_category": target,
            "region": region,
            "promo_start": start.isoformat(),
            "promo_end": end.isoformat(),
            "discount_pct": discount,
        })
    return pd.DataFrame(rows)
