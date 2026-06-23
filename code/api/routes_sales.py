"""Read-only routes over gold marts + the champion forecast.

Routes are deliberately thin: query parameters in, services do the work,
Pydantic shapes the response. No business logic here.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Query

from . import services
from .deps import get_db_path
from .models import (
    ForecastResponse,
    SalesByCategoryResponse,
    SalesByGeoResponse,
    SalesGapResponse,
    SalesYoYResponse,
)

router = APIRouter(tags=["sales"])


@router.get("/sales/by-geo", response_model=SalesByGeoResponse)
def sales_by_geo(
    metric_type: str | None = Query(None, description="sell_in | sell_out"),
    region:      str | None = Query(None),
    state:       str | None = Query(None),
    year:        int | None = Query(None),
    db_path: Path = Depends(get_db_path),
) -> SalesByGeoResponse:
    rows = services.get_sales_by_geo(
        db_path,
        metric_type=metric_type,
        region=region,
        state=state,
        year=year,
    )
    return SalesByGeoResponse(count=len(rows), rows=rows)


@router.get("/sales/by-category", response_model=SalesByCategoryResponse)
def sales_by_category(
    metric_type: str | None = Query(None),
    category:    str | None = Query(None),
    region:      str | None = Query(None),
    year:        int | None = Query(None),
    db_path: Path = Depends(get_db_path),
) -> SalesByCategoryResponse:
    rows = services.get_sales_by_category(
        db_path,
        metric_type=metric_type,
        category=category,
        region=region,
        year=year,
    )
    return SalesByCategoryResponse(count=len(rows), rows=rows)


@router.get("/sales/yoy", response_model=SalesYoYResponse)
def sales_yoy(
    metric_type: str | None = Query(None),
    state:       str | None = Query(None),
    db_path: Path = Depends(get_db_path),
) -> SalesYoYResponse:
    rows = services.get_sales_yoy(
        db_path,
        metric_type=metric_type,
        state=state,
    )
    return SalesYoYResponse(count=len(rows), rows=rows)


@router.get("/sales/gap", response_model=SalesGapResponse)
def sales_gap(
    region: str | None = Query(None),
    db_path: Path = Depends(get_db_path),
) -> SalesGapResponse:
    rows = services.get_sales_gap(db_path, region=region)
    return SalesGapResponse(count=len(rows), rows=rows)


@router.get("/forecast", response_model=ForecastResponse)
def forecast(
    metric_type: str | None = Query(None),
    category:    str | None = Query(None),
    region:      str | None = Query(None),
    db_path: Path = Depends(get_db_path),
) -> ForecastResponse:
    rows = services.get_forecast(
        db_path,
        metric_type=metric_type,
        category=category,
        region=region,
    )
    return ForecastResponse(count=len(rows), rows=rows)
