"""Pydantic request + response models. One per endpoint pair."""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field

# ----------------------------------------------------------- /health


class HealthResponse(BaseModel):
    status: str


# ------------------------------------------------ /sales/* shared envelope


class _Envelope(BaseModel):
    count: int
    rows: list[dict[str, Any]]


class SalesByGeoResponse(_Envelope):
    pass


class SalesByCategoryResponse(_Envelope):
    pass


class SalesYoYResponse(_Envelope):
    pass


class SalesGapResponse(_Envelope):
    pass


class ForecastResponse(_Envelope):
    pass


# --------------------------------------------------------- /insights/*


class NarrateRequest(BaseModel):
    filters: dict[str, str | None] = Field(default_factory=dict)


class NarrateResponse(BaseModel):
    prose: str
    numbers_used: dict[str, Any]


class AskRequest(BaseModel):
    question: str


class AskResponse(BaseModel):
    generated_sql: str
    rows: list[dict[str, Any]]
    answer: str
    guard_reason: str | None = None


# ------------------------------------------------------- query param helpers


class GeoQuery(BaseModel):
    metric_type: str | None = None
    region:      str | None = None
    state:       str | None = None
    year:        int | None = None


class CategoryQuery(BaseModel):
    metric_type: str | None = None
    category:    str | None = None
    region:      str | None = None
    year:        int | None = None


class YoYQuery(BaseModel):
    metric_type: str | None = None
    state:       str | None = None


class GapQuery(BaseModel):
    region: str | None = None


class ForecastQuery(BaseModel):
    metric_type: str | None = None
    category:    str | None = None
    region:      str | None = None


__all__ = [
    "HealthResponse",
    "SalesByGeoResponse",
    "SalesByCategoryResponse",
    "SalesYoYResponse",
    "SalesGapResponse",
    "ForecastResponse",
    "NarrateRequest",
    "NarrateResponse",
    "AskRequest",
    "AskResponse",
    "GeoQuery",
    "CategoryQuery",
    "YoYQuery",
    "GapQuery",
    "ForecastQuery",
]


# Sentinel — last-seen date for test/sanity probes. Pure type, no logic.
_TODAY: date = date.today()
