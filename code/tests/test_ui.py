"""Tests for the Streamlit UI thin client.

We don't need a running API or a live Streamlit server for CI. The UI is
a thin HTTP client; the only thing that can break in isolation is the
HTTP wrapping (URL / params / error handling). Tests mock `requests.get`
and `requests.post` and verify:

- every wrapper hits the expected path with the expected params,
- `None`-valued filters are stripped (server only sees what the user picked),
- non-2xx / network failure raises `APIError`,
- `filters` plumbing in views picks only the keys the wrapped endpoint
  accepts (smoke-test the `_filters_for` helper),
- the modules import cleanly (catches any syntax / import-graph errors).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from ui import api_client, views

# ----------------------------------------------------------- import smoke

def test_ui_modules_import_cleanly():
    # Importing `ui` re-exports api_client + views; verify they're callable.
    import ui
    assert hasattr(ui, "api_client")
    assert hasattr(ui, "views")
    assert hasattr(ui.views, "render_geo_view")
    assert hasattr(ui.views, "render_ask_box")


# ----------------------------------------------------------- _drop_none

def test_drop_none_strips_none_and_empty_strings():
    out = api_client._drop_none({"a": 1, "b": None, "c": "", "d": "x"})
    assert out == {"a": 1, "d": "x"}


# ---------------------------------------------------------- GET wrappers

def _fake_response(payload, status_code=200):
    r = MagicMock(spec=requests.Response)
    r.status_code = status_code
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


@patch("ui.api_client.requests.get")
def test_sales_by_geo_builds_correct_url_and_params(mock_get):
    mock_get.return_value = _fake_response({"count": 0, "rows": []})
    api_client.sales_by_geo(
        metric_type="sell_in",
        year=2025,
        region="West",
        base_url="http://api.test",
    )
    mock_get.assert_called_once()
    args, kwargs = mock_get.call_args
    assert args[0] == "http://api.test/sales/by-geo"
    assert kwargs["params"] == {"metric_type": "sell_in",
                                 "region": "West",
                                 "year": 2025}
    # None-valued filters MUST be stripped.
    assert "state" not in kwargs["params"]


@patch("ui.api_client.requests.get")
def test_forecast_includes_only_set_filters(mock_get):
    mock_get.return_value = _fake_response({"count": 6, "rows": []})
    api_client.forecast(
        metric_type="sell_in",
        category="Dairy",
        region=None,
        base_url="http://api.test",
    )
    _, kwargs = mock_get.call_args
    assert kwargs["params"] == {"metric_type": "sell_in", "category": "Dairy"}


@patch("ui.api_client.requests.get")
def test_sales_yoy_with_empty_filters(mock_get):
    mock_get.return_value = _fake_response({"count": 0, "rows": []})
    api_client.sales_yoy(base_url="http://api.test")
    _, kwargs = mock_get.call_args
    assert kwargs["params"] == {}


@patch("ui.api_client.requests.get")
def test_sales_gap_passes_region(mock_get):
    mock_get.return_value = _fake_response({"count": 5, "rows": []})
    api_client.sales_gap(region="West", base_url="http://api.test")
    args, kwargs = mock_get.call_args
    assert args[0] == "http://api.test/sales/gap"
    assert kwargs["params"] == {"region": "West"}


@patch("ui.api_client.requests.get")
def test_health(mock_get):
    mock_get.return_value = _fake_response({"status": "ok"})
    assert api_client.health(base_url="http://api.test") == {"status": "ok"}
    args, _ = mock_get.call_args
    assert args[0] == "http://api.test/health"


# ---------------------------------------------------------- POST wrappers

@patch("ui.api_client.requests.post")
def test_narrate_posts_filters_envelope(mock_post):
    mock_post.return_value = _fake_response({"prose": "x", "numbers_used": {}})
    api_client.narrate({"region": "West"}, base_url="http://api.test")
    args, kwargs = mock_post.call_args
    assert args[0] == "http://api.test/insights/narrate"
    assert kwargs["json"] == {"filters": {"region": "West"}}


@patch("ui.api_client.requests.post")
def test_ask_posts_question_envelope(mock_post):
    mock_post.return_value = _fake_response(
        {"generated_sql": "SELECT 1", "rows": [], "answer": "ok",
         "guard_reason": None}
    )
    api_client.ask("how much?", base_url="http://api.test")
    args, kwargs = mock_post.call_args
    assert args[0] == "http://api.test/insights/ask"
    assert kwargs["json"] == {"question": "how much?"}


# ---------------------------------------------------------- error handling

@patch("ui.api_client.requests.get")
def test_network_error_raises_apierror(mock_get):
    mock_get.side_effect = requests.ConnectionError("connection refused")
    with pytest.raises(api_client.APIError, match="GET /health failed"):
        api_client.health(base_url="http://api.test")


@patch("ui.api_client.requests.get")
def test_non_2xx_raises_apierror(mock_get):
    bad = MagicMock(spec=requests.Response)
    bad.raise_for_status.side_effect = requests.HTTPError("500 Server Error")
    mock_get.return_value = bad
    with pytest.raises(api_client.APIError, match="GET /sales/by-geo failed"):
        api_client.sales_by_geo(base_url="http://api.test")


@patch("ui.api_client.requests.post")
def test_post_network_error_raises_apierror(mock_post):
    mock_post.side_effect = requests.Timeout("read timeout")
    with pytest.raises(api_client.APIError, match="POST /insights/ask failed"):
        api_client.ask("anything?", base_url="http://api.test")


# ---------------------------------------------------------- view helpers

def test_filters_for_picks_only_requested_keys():
    filters = {"metric_type": "sell_in", "region": None, "category": "Dairy",
               "year": 2025, "state": "CA"}
    out = views._filters_for(["metric_type", "category"], filters)
    assert out == {"metric_type": "sell_in", "category": "Dairy"}


def test_filters_for_drops_none_values():
    filters = {"metric_type": "sell_in", "region": None}
    out = views._filters_for(["metric_type", "region"], filters)
    assert "region" not in out


def test_rows_or_empty_returns_empty_dataframe_for_no_rows():
    df = views._rows_or_empty({"count": 0, "rows": []})
    assert df.empty


def test_rows_or_empty_returns_populated_dataframe():
    df = views._rows_or_empty({"count": 2, "rows": [
        {"region": "West", "revenue_usd": 100.0},
        {"region": "East", "revenue_usd": 80.0},
    ]})
    assert len(df) == 2
    assert set(df.columns) == {"region", "revenue_usd"}
