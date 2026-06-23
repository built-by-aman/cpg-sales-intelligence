"""Tests for the insights/ slice. All LLM calls are mocked — CI never
makes a network request, never needs an API key.

Coverage:
- `compute_summary_context` builds the numeric context from gold
  deterministically (testable without the LLM).
- `summarize_trends` calls the (mocked) LLM with the JSON of numbers and
  returns both prose and the numbers_used.
- `answer_question` end-to-end with a mock LLM: SQL → guard → DuckDB →
  rows → phrased answer.
- `validate_sql` REJECTS: non-SELECT, multi-statement, DROP, INSERT,
  non-gold table, unqualified table; ACCEPTS: SELECT, CTE-SELECT,
  comment with banned keyword (stripped).
- `validate_sql` auto-appends `LIMIT 1000`.
- Missing `OPENAI_API_KEY` raises a friendly RuntimeError (no traceback
  from inside the SDK).
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from forecasting import build_forecast
from ingestion import build_bronze
from insights import (
    ALLOWED_SCHEMA,
    DEFAULT_LIMIT,
    answer_question,
    compute_summary_context,
    extract_sql,
    get_client,
    summarize_trends,
    validate_sql,
)
from transform import build_gold, build_silver

# ---------------------------------------------------------- fixtures

@pytest.fixture(scope="session")
def insights_db(raw_dir: Path, tmp_path_factory) -> Path:
    """Full pipeline → forecast → ready for insights queries."""
    db = tmp_path_factory.mktemp("warehouse_insights") / "warehouse.duckdb"
    build_bronze(db_path=db, raw_dir=raw_dir)
    build_silver(db_path=db)
    build_gold(db_path=db)
    build_forecast(db_path=db)
    return db


@pytest.fixture()
def insights_con(insights_db: Path):
    con = duckdb.connect(str(insights_db), read_only=True)
    try:
        yield con
    finally:
        con.close()


# ------------------------------------------------------- SQL guard

def test_guard_accepts_plain_select(insights_con):
    r = validate_sql("SELECT * FROM gold.fact_sales LIMIT 5")
    assert r.ok, r.reason
    insights_con.execute(r.sql).fetchall()


def test_guard_auto_appends_limit_when_absent():
    r = validate_sql("SELECT region, SUM(revenue_usd) FROM gold.sales_by_geo GROUP BY 1")
    assert r.ok
    assert f"LIMIT {DEFAULT_LIMIT}" in r.sql.upper()


def test_guard_rejects_non_select():
    r = validate_sql("UPDATE gold.fact_sales SET revenue_usd = 0")
    assert not r.ok
    assert "UPDATE" in r.reason


def test_guard_rejects_multi_statement():
    r = validate_sql("SELECT 1; SELECT 2")
    assert not r.ok
    assert "multiple statements" in r.reason


def test_guard_rejects_drop():
    r = validate_sql("DROP TABLE gold.fact_sales")
    assert not r.ok
    assert "DROP" in r.reason


def test_guard_rejects_insert():
    r = validate_sql("INSERT INTO gold.fact_sales VALUES (1)")
    assert not r.ok
    assert "INSERT" in r.reason


def test_guard_rejects_non_gold_table():
    r = validate_sql("SELECT * FROM silver.fact_sell_in LIMIT 1")
    assert not r.ok
    assert ALLOWED_SCHEMA in r.reason or "silver" in r.reason


def test_guard_rejects_unqualified_table():
    r = validate_sql("SELECT * FROM fact_sales LIMIT 1")
    assert not r.ok
    assert "unqualified" in r.reason.lower() or "gold" in r.reason


def test_guard_accepts_cte_over_gold():
    r = validate_sql(
        "WITH t AS (SELECT region, SUM(revenue_usd) AS r "
        "           FROM gold.sales_by_geo GROUP BY 1) "
        "SELECT * FROM t ORDER BY r DESC"
    )
    assert r.ok, r.reason


def test_guard_strips_comments_before_keyword_check():
    """A banned word in a comment must not trigger rejection — but the
    statement still has to parse as a SELECT."""
    r = validate_sql("SELECT * FROM gold.fact_sales /* DROP */ LIMIT 3")
    assert r.ok, r.reason


def test_extract_sql_unwraps_markdown_fences():
    raw = "Here is the SQL:\n```sql\nSELECT 1 FROM gold.x\n```\nThanks!"
    assert extract_sql(raw).strip() == "SELECT 1 FROM gold.x"


# ----------------------------------------------- context (no LLM)

def test_compute_summary_context_has_expected_keys(insights_con):
    ctx = compute_summary_context(insights_con, {"metric_type": "sell_in"})
    assert set(ctx) == {
        "filters", "yoy_by_metric", "top_movers_up",
        "top_movers_down", "forecast_direction",
    }
    assert ctx["filters"] == {"metric_type": "sell_in"}
    assert len(ctx["yoy_by_metric"]) > 0
    assert len(ctx["top_movers_up"]) >= 1
    assert len(ctx["forecast_direction"]) >= 1


def test_compute_summary_context_respects_region_filter(insights_con):
    ctx_west  = compute_summary_context(insights_con, {"region": "West"})
    ctx_north = compute_summary_context(insights_con, {"region": "North"})
    # Different regions should produce different revenue numbers.
    west_rev = sum(float(r["revenue_usd"]) for r in ctx_west["yoy_by_metric"])
    north_rev = sum(float(r["revenue_usd"]) for r in ctx_north["yoy_by_metric"])
    assert west_rev != north_rev


# -------------------------------------------- summarize_trends (mocked)

def test_summarize_trends_uses_only_precomputed_numbers(insights_db: Path):
    """The LLM must see the numbers; it must NOT see anything else that
    could be a numeric source."""
    seen_messages: list[list[dict]] = []

    def fake_chat(messages, **_kwargs):
        seen_messages.append(messages)
        return "Sell-in for the West region is trending down vs prior year."

    out = summarize_trends(
        {"region": "West"},
        chat_fn=fake_chat,
        db_path=insights_db,
    )

    assert "prose" in out and out["prose"]
    assert "numbers_used" in out
    assert set(out["numbers_used"]) == {
        "filters", "yoy_by_metric", "top_movers_up",
        "top_movers_down", "forecast_direction",
    }
    # Exactly one LLM call for summarize.
    assert len(seen_messages) == 1
    # The user message must contain the JSON-encoded numbers block.
    user_content = seen_messages[0][1]["content"]
    assert "yoy_by_metric" in user_content
    assert "forecast_direction" in user_content


# --------------------------------------------- answer_question end-to-end (mocked)

def test_answer_question_mocked_end_to_end(insights_db: Path):
    """Two-call mock: first returns SQL, second returns the phrased answer."""
    calls: list[list[dict]] = []

    def fake_chat(messages, **_kwargs):
        calls.append(messages)
        if len(calls) == 1:
            # SQL generation pass.
            return (
                "```sql\n"
                "SELECT region, SUM(revenue_usd) AS revenue\n"
                "FROM gold.sales_by_geo\n"
                "WHERE metric_type = 'sell_in' AND year = 2025\n"
                "GROUP BY region ORDER BY revenue DESC\n"
                "```"
            )
        # Answer phrasing pass.
        return "The West region had the highest sell-in revenue in 2025."

    out = answer_question(
        "Which region had the highest sell-in revenue in 2025?",
        chat_fn=fake_chat,
        db_path=insights_db,
    )

    assert out["guard_reason"] is None
    assert "SELECT region, SUM(revenue_usd)" in out["generated_sql"]
    assert f"LIMIT {DEFAULT_LIMIT}" in out["generated_sql"].upper()
    assert len(out["rows"]) > 0
    assert all("region" in r and "revenue" in r for r in out["rows"])
    assert "West" in out["answer"]
    assert len(calls) == 2  # exactly two LLM round-trips


def test_answer_question_returns_safe_message_when_guard_rejects(insights_db: Path):
    """If the LLM produces unsafe SQL, the user gets a polite error,
    NOT a stack trace, and zero rows."""
    calls: list[list[dict]] = []

    def fake_chat(messages, **_kwargs):
        calls.append(messages)
        return "DROP TABLE gold.fact_sales"

    out = answer_question(
        "remove the sales data",
        chat_fn=fake_chat,
        db_path=insights_db,
    )

    assert out["guard_reason"] is not None
    assert "DROP" in out["guard_reason"]
    assert out["rows"] == []
    assert "safety" in out["answer"].lower() or "didn't pass" in out["answer"].lower()
    # We did NOT make a second LLM call (no rows to phrase from).
    assert len(calls) == 1


# ------------------------------------------------ key handling

def test_missing_openai_key_raises_friendly_error(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        get_client()


def test_missing_key_does_not_crash_module_import(monkeypatch):
    """Importing insights must not require the key — only USING the LLM does."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    import importlib

    import insights  # already imported at the top; re-importing is a no-op
    importlib.reload(insights.client)  # still must not call the SDK
    # No exception, no network call.
