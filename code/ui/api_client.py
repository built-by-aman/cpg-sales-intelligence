"""Typed HTTP wrappers around the FastAPI service.

One function per route. Every wrapper drops `None`-valued filters before
issuing the request so the API only sees what the user actually selected.
On network failure / non-2xx, raise `APIError` — the views catch this and
render a friendly message instead of a stack trace.

Tests inject a fake `base_url=` (or patch `requests.get`/`requests.post`)
so CI never depends on a running server.
"""

from __future__ import annotations

from typing import Any

import requests

from .config import API_BASE_URL, REQUEST_TIMEOUT_SECONDS


class APIError(RuntimeError):
    """Raised when the API is unreachable or returns a non-2xx response."""


def _drop_none(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None and v != ""}


def _get(path: str, params: dict | None = None, *, base_url: str | None = None) -> dict:
    url = f"{base_url or API_BASE_URL}{path}"
    try:
        resp = requests.get(url, params=_drop_none(params or {}),
                            timeout=REQUEST_TIMEOUT_SECONDS)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise APIError(f"GET {path} failed: {exc}") from exc
    return resp.json()


def _post(path: str, body: dict, *, base_url: str | None = None) -> dict:
    url = f"{base_url or API_BASE_URL}{path}"
    try:
        resp = requests.post(url, json=body, timeout=REQUEST_TIMEOUT_SECONDS)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise APIError(f"POST {path} failed: {exc}") from exc
    return resp.json()


# ---------------------------------------------------------- public wrappers


def health(*, base_url: str | None = None) -> dict:
    return _get("/health", base_url=base_url)


def sales_by_geo(
    *,
    metric_type: str | None = None,
    region:      str | None = None,
    state:       str | None = None,
    year:        int | None = None,
    base_url:    str | None = None,
) -> dict:
    return _get("/sales/by-geo", {
        "metric_type": metric_type, "region": region,
        "state":       state,       "year":   year,
    }, base_url=base_url)


def sales_by_category(
    *,
    metric_type: str | None = None,
    category:    str | None = None,
    region:      str | None = None,
    year:        int | None = None,
    base_url:    str | None = None,
) -> dict:
    return _get("/sales/by-category", {
        "metric_type": metric_type, "category": category,
        "region":      region,       "year":     year,
    }, base_url=base_url)


def sales_yoy(
    *,
    metric_type: str | None = None,
    state:       str | None = None,
    base_url:    str | None = None,
) -> dict:
    return _get("/sales/yoy", {
        "metric_type": metric_type, "state": state,
    }, base_url=base_url)


def sales_gap(*, region: str | None = None, base_url: str | None = None) -> dict:
    return _get("/sales/gap", {"region": region}, base_url=base_url)


def forecast(
    *,
    metric_type: str | None = None,
    category:    str | None = None,
    region:      str | None = None,
    base_url:    str | None = None,
) -> dict:
    return _get("/forecast", {
        "metric_type": metric_type, "category": category, "region": region,
    }, base_url=base_url)


def narrate(filters: dict, *, base_url: str | None = None) -> dict:
    return _post("/insights/narrate", {"filters": filters}, base_url=base_url)


def ask(question: str, *, base_url: str | None = None) -> dict:
    return _post("/insights/ask", {"question": question}, base_url=base_url)
