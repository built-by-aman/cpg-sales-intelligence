"""FastAPI TestClient tests. No live OpenAI calls (chat_fn injected).

Coverage:
- /health is OK.
- /docs renders; OpenAPI advertises the expected route set.
- /sales/* and /forecast return the right shape; /sales/by-geo reconciles
  against a direct gold total.
- /insights/narrate works with a stub chat_fn (one LLM call).
- /insights/ask end-to-end with a two-call stub chat_fn — SQL → guard →
  DuckDB → phrased answer.
- /insights/ask reject path populates guard_reason and returns rows=[].
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from api import app
from api.deps import get_chat_fn, get_db_path
from forecasting import build_forecast
from ingestion import build_bronze
from transform import build_gold, build_silver

# -------------------------------------------------- session fixtures

@pytest.fixture(scope="session")
def api_db(raw_dir: Path, tmp_path_factory) -> Path:
    """Full pipeline + forecast — the API points at this warehouse."""
    db = tmp_path_factory.mktemp("warehouse_api") / "warehouse.duckdb"
    build_bronze(db_path=db, raw_dir=raw_dir)
    build_silver(db_path=db)
    build_gold(db_path=db)
    build_forecast(db_path=db)
    return db


@pytest.fixture()
def client(api_db: Path):
    """TestClient with db_path overridden to the session test warehouse."""
    app.dependency_overrides[get_db_path] = lambda: api_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# --------------------------------------------------- /health + /docs

def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_docs_renders(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_openapi_advertises_expected_routes(client):
    spec = client.get("/openapi.json").json()
    advertised = set(spec["paths"].keys())
    expected = {
        "/health",
        "/sales/by-geo", "/sales/by-category", "/sales/yoy", "/sales/gap",
        "/forecast",
        "/insights/narrate", "/insights/ask",
    }
    assert expected <= advertised, f"missing routes: {expected - advertised}"


# -------------------------------------------------- /sales/* + /forecast

def test_sales_by_geo_shape_and_filter(client):
    r = client.get("/sales/by-geo", params={"metric_type": "sell_in", "year": 2025})
    assert r.status_code == 200
    body = r.json()
    assert body["count"] > 0
    assert len(body["rows"]) == body["count"]
    row = body["rows"][0]
    assert set(row) == {"metric_type", "region", "state", "year", "month", "revenue_usd", "units"}
    assert all(r["metric_type"] == "sell_in" for r in body["rows"])
    assert all(r["year"] == 2025 for r in body["rows"])


def test_sales_by_geo_reconciles_against_direct_gold_total(client, api_db: Path):
    """API total must equal a direct gold query for the same slice."""
    r = client.get("/sales/by-geo", params={"metric_type": "sell_in"})
    api_total = sum(row["revenue_usd"] for row in r.json()["rows"])

    con = duckdb.connect(str(api_db), read_only=True)
    try:
        expected = float(con.execute("""
            SELECT SUM(revenue_usd) FROM gold.sales_by_geo
            WHERE metric_type = 'sell_in'
        """).fetchone()[0])
    finally:
        con.close()

    assert abs(api_total - expected) < 0.01, \
        f"API total {api_total:.4f} != gold total {expected:.4f}"


def test_sales_by_category_shape(client):
    r = client.get("/sales/by-category", params={"category": "Dairy"})
    body = r.json()
    assert body["count"] > 0
    cols = set(body["rows"][0])
    assert cols == {
        "metric_type", "category", "sub_category", "region",
        "year", "month", "revenue_usd", "units",
    }
    assert all(row["category"] == "Dairy" for row in body["rows"])


def test_sales_yoy_shape_and_null_prior_for_earliest_year(client):
    r = client.get("/sales/yoy", params={"state": "CA"})
    body = r.json()
    assert body["count"] > 0
    first = body["rows"][0]
    assert {"metric_type", "state", "year", "revenue_usd",
            "prior_year_revenue_usd", "yoy_pct"} == set(first)
    # By construction the earliest year per (metric, state) has NULL prior.
    by_key: dict[tuple, list] = {}
    for r_ in body["rows"]:
        by_key.setdefault((r_["metric_type"], r_["state"]), []).append(r_)
    for _, rows in by_key.items():
        rows.sort(key=lambda x: x["year"])
        assert rows[0]["prior_year_revenue_usd"] is None
        assert rows[0]["yoy_pct"] is None


def test_sales_gap_shape(client):
    r = client.get("/sales/gap", params={"region": "West"})
    body = r.json()
    assert body["count"] > 0
    row = body["rows"][0]
    assert {"region", "year", "month", "sell_in_units",
            "sell_out_units", "gap_units", "ratio"} == set(row)
    assert all(row["region"] == "West" for row in body["rows"])


def test_forecast_returns_champion_rows(client):
    r = client.get("/forecast", params={
        "metric_type": "sell_in", "category": "Dairy", "region": "North",
    })
    body = r.json()
    assert body["count"] == 6  # FORECAST_HORIZON
    row = body["rows"][0]
    assert {"metric_type", "category", "region", "forecast_month",
            "predicted_revenue_usd", "champion_model", "champion_mape",
            "lower", "upper"} == set(row)
    # Exactly one champion model for the series.
    assert {r_["champion_model"] for r_ in body["rows"]} == \
        {body["rows"][0]["champion_model"]}


def test_forecast_excludes_unknown_category(client):
    r = client.get("/forecast")
    cats = {row["category"] for row in r.json()["rows"]}
    assert "UNKNOWN" not in cats


# ----------------------------------------------------------- /insights/*

def test_insights_narrate_mocked(client):
    """summarize_trends gets called via the route with a stub chat_fn."""
    calls: list[list[dict]] = []

    def fake_chat(messages, **_kwargs):
        calls.append(messages)
        return "Sell-in revenue in the West is trending down vs prior year."

    app.dependency_overrides[get_chat_fn] = lambda: fake_chat
    try:
        r = client.post("/insights/narrate", json={"filters": {"region": "West"}})
    finally:
        app.dependency_overrides.pop(get_chat_fn, None)

    assert r.status_code == 200
    body = r.json()
    assert body["prose"].startswith("Sell-in")
    assert "yoy_by_metric" in body["numbers_used"]
    assert len(calls) == 1
    assert "yoy_by_metric" in calls[0][1]["content"]


def test_insights_ask_mocked_end_to_end(client):
    """/insights/ask with a two-call mock chat_fn (SQL gen → answer phrasing)."""
    calls: list[list[dict]] = []

    def fake_chat(messages, **_kwargs):
        calls.append(messages)
        if len(calls) == 1:
            return (
                "```sql\n"
                "SELECT region, SUM(revenue_usd) AS revenue\n"
                "FROM gold.sales_by_geo\n"
                "WHERE metric_type = 'sell_in' AND year = 2025\n"
                "GROUP BY region ORDER BY revenue DESC\n"
                "```"
            )
        return "The West region had the highest sell-in revenue in 2025."

    app.dependency_overrides[get_chat_fn] = lambda: fake_chat
    try:
        r = client.post(
            "/insights/ask",
            json={"question": "Which region had the highest sell-in revenue in 2025?"},
        )
    finally:
        app.dependency_overrides.pop(get_chat_fn, None)

    assert r.status_code == 200
    body = r.json()
    assert body["guard_reason"] is None
    assert "SELECT region, SUM(revenue_usd)" in body["generated_sql"]
    assert "LIMIT" in body["generated_sql"].upper()
    assert len(body["rows"]) > 0
    assert "West" in body["answer"]
    assert len(calls) == 2  # two LLM round-trips


def test_insights_ask_unsafe_sql_returns_guard_reason(client):
    """If the LLM emits unsafe SQL, the route returns a safe message and
    populates guard_reason instead of executing anything."""
    calls: list[list[dict]] = []

    def fake_chat(messages, **_kwargs):
        calls.append(messages)
        return "DROP TABLE gold.fact_sales"

    app.dependency_overrides[get_chat_fn] = lambda: fake_chat
    try:
        r = client.post("/insights/ask", json={"question": "delete everything"})
    finally:
        app.dependency_overrides.pop(get_chat_fn, None)

    assert r.status_code == 200
    body = r.json()
    assert body["guard_reason"] is not None
    assert "DROP" in body["guard_reason"]
    assert body["rows"] == []
    assert len(calls) == 1  # the phrasing call was skipped
