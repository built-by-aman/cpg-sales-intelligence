"""Forecasting: monthly revenue prediction via seasonal-naive + pooled LinReg."""

from .forecast import (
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
]
