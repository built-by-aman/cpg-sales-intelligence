"""Forecasting: monthly revenue prediction via seasonal-naive + pooled LinReg."""

from .forecast import (
    EXCLUDED_CATEGORIES,
    FORECAST_HORIZON,
    HOLDOUT_MONTHS,
    RANDOM_SEED,
    build_forecast,
)

__all__ = [
    "build_forecast",
    "FORECAST_HORIZON",
    "HOLDOUT_MONTHS",
    "RANDOM_SEED",
    "EXCLUDED_CATEGORIES",
]
