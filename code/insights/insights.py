"""LLM-narrated insights over `gold.*` — the LIBRARY the API will call.

Two public functions, both supporting dependency injection of the LLM call
so tests stay mock-only and CI never makes a network request:

- `summarize_trends(filters, *, chat_fn=None, db_path=None)`
  Computes YoY + top movers + champion-forecast direction in **SQL**,
  then asks the LLM for a short paragraph **using only those numbers**.
  Returns `{'prose': str, 'numbers_used': dict}`.

- `answer_question(question, *, chat_fn=None, db_path=None)`
  Two LLM round-trips: (1) given the gold schema, generate a single
  read-only SELECT; (2) given the rows that query returned, phrase the
  answer. Between the two, `sql_guard.validate_sql` runs and the
  approved SQL executes on a **read-only** DuckDB connection.
  Returns `{'generated_sql': str, 'rows': list[dict], 'answer': str,
              'guard_reason': str | None}`.

The LLM never invents numbers in either path:

- For `summarize_trends`, the prompt explicitly says "use only the numbers
  in the JSON block, do not introduce new figures".
- For `answer_question`, the answer prompt receives the SQL rows and is
  told to phrase only from them.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import duckdb
import pandas as pd

from config import CONFIG

from .client import chat as default_chat
from .sql_guard import extract_sql, validate_sql

log = logging.getLogger(__name__)


# ----------------------------------------------------------- context (SQL)


def _scalar(con: duckdb.DuckDBPyConnection, sql: str, params: list | None = None):
    row = con.execute(sql, params or []).fetchone()
    return row[0] if row else None


def _df(con: duckdb.DuckDBPyConnection, sql: str, params: list | None = None) -> pd.DataFrame:
    return con.execute(sql, params or []).fetchdf()


def compute_summary_context(
    con: duckdb.DuckDBPyConnection, filters: dict | None = None
) -> dict:
    """Build the numeric context for summarize_trends — pure SQL, no LLM.

    Filters keys (any optional): `metric_type`, `region`, `category`.
    """
    filters = filters or {}
    metric = filters.get("metric_type")
    region = filters.get("region")
    category = filters.get("category")

    # YoY at (metric_type) granularity, region-filtered if requested.
    yoy_geo = _df(con, """
        WITH annual AS (
            SELECT metric_type, year, SUM(revenue_usd)::DOUBLE AS revenue_usd
            FROM gold.sales_by_geo
            WHERE (? IS NULL OR metric_type = ?)
              AND (? IS NULL OR region      = ?)
            GROUP BY 1, 2
        )
        SELECT metric_type, year, revenue_usd,
               LAG(revenue_usd) OVER (PARTITION BY metric_type ORDER BY year) AS prior_year_revenue_usd
        FROM annual
        ORDER BY metric_type, year
    """, [metric, metric, region, region])

    # Top movers in the most recent calendar year (compared to the prior).
    movers = _df(con, """
        WITH annual AS (
            SELECT metric_type, category, region, year, SUM(revenue_usd)::DOUBLE AS revenue_usd
            FROM gold.sales_by_category
            WHERE (? IS NULL OR metric_type = ?)
              AND (? IS NULL OR region      = ?)
              AND (? IS NULL OR category    = ?)
            GROUP BY 1, 2, 3, 4
        ), lagged AS (
            SELECT *, LAG(revenue_usd) OVER (
                PARTITION BY metric_type, category, region ORDER BY year
            ) AS prior
            FROM annual
        )
        SELECT metric_type, category, region, year, revenue_usd, prior,
               (revenue_usd - prior) / NULLIF(prior, 0) AS yoy_pct
        FROM lagged
        WHERE prior IS NOT NULL
          AND year = (SELECT MAX(year) FROM lagged WHERE prior IS NOT NULL)
        ORDER BY yoy_pct DESC NULLS LAST
    """, [metric, metric, region, region, category, category])
    top_up = movers.head(3).to_dict("records")
    top_down = movers.tail(3).iloc[::-1].to_dict("records")

    # Forecast direction: avg champion forecast vs avg of last 3 actuals
    # of the same series, aggregated to metric_type granularity.
    fc = _df(con, """
        WITH last_actual AS (
            SELECT metric_type, region, AVG(revenue_usd) AS recent_actual_avg
            FROM (
                SELECT
                    metric_type, region, year, month,
                    SUM(revenue_usd) AS revenue_usd,
                    ROW_NUMBER() OVER (
                        PARTITION BY metric_type, region
                        ORDER BY year DESC, month DESC
                    ) AS rn
                FROM gold.sales_by_geo
                WHERE (? IS NULL OR metric_type = ?)
                  AND (? IS NULL OR region      = ?)
                GROUP BY 1, 2, 3, 4
            )
            WHERE rn <= 3
            GROUP BY metric_type, region
        ),
        fc AS (
            SELECT metric_type, region, AVG(predicted_revenue_usd) AS forecast_avg
            FROM gold.forecast_champion
            WHERE (? IS NULL OR metric_type = ?)
              AND (? IS NULL OR region      = ?)
              AND (? IS NULL OR category    = ?)
            GROUP BY 1, 2
        )
        SELECT
            fc.metric_type,
            AVG(fc.forecast_avg)       AS forecast_avg,
            AVG(la.recent_actual_avg)  AS recent_actual_avg,
            CASE WHEN AVG(la.recent_actual_avg) = 0 THEN NULL
                 ELSE AVG(fc.forecast_avg) / AVG(la.recent_actual_avg) - 1
            END                        AS direction_pct
        FROM fc JOIN last_actual la USING (metric_type, region)
        GROUP BY fc.metric_type
        ORDER BY fc.metric_type
    """, [metric, metric, region, region, metric, metric, region, region, category, category])

    return {
        "filters":            {k: v for k, v in filters.items() if v is not None},
        "yoy_by_metric":      yoy_geo.to_dict("records"),
        "top_movers_up":      top_up,
        "top_movers_down":    top_down,
        "forecast_direction": fc.to_dict("records"),
    }


# --------------------------------------------------------- summarize_trends


_SUMMARIZE_SYSTEM = (
    "You are a concise CPG sales analyst. You receive a JSON block of "
    "PRE-COMPUTED numbers and write a short plain-English paragraph "
    "(3 to 5 sentences) narrating the highlights. "
    "Hard rules:\n"
    "- Use ONLY the numbers present in the JSON. Do NOT introduce any "
    "  figure that does not appear there.\n"
    "- Do NOT compute new statistics. If a number is not in the JSON, "
    "  do not state it.\n"
    "- Do not return markdown. Just plain text."
)


def summarize_trends(
    filters: dict | None = None,
    *,
    chat_fn=None,
    db_path: str | Path | None = None,
) -> dict:
    """Produce a short narration of recent trends + forecast direction.

    Returns `{'prose', 'numbers_used'}`. The LLM only sees `numbers_used`;
    it cannot introduce new figures. `chat_fn` is injectable for tests.
    """
    chat_fn = chat_fn or default_chat
    db_path = Path(db_path) if db_path else CONFIG.db_path

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        numbers = compute_summary_context(con, filters)
    finally:
        con.close()

    user_msg = (
        "Filters: "
        + (json.dumps(numbers["filters"]) or "{}")
        + "\n\nNumbers (the ONLY figures you may quote):\n"
        + json.dumps(
            {k: v for k, v in numbers.items() if k != "filters"},
            indent=2,
            default=str,
        )
        + "\n\nWrite the 3–5 sentence summary."
    )

    prose = chat_fn(
        [
            {"role": "system", "content": _SUMMARIZE_SYSTEM},
            {"role": "user",   "content": user_msg},
        ]
    )

    return {"prose": prose.strip(), "numbers_used": numbers}


# ---------------------------------------------------------- answer_question


_TEXT2SQL_SYSTEM = (
    "You generate a single read-only SQL SELECT statement over DuckDB. "
    "Constraints (ENFORCED by a downstream validator that will reject "
    "anything else):\n"
    "- Exactly one statement, starting with SELECT.\n"
    "- Read-only: no INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/ATTACH/COPY/"
    "  PRAGMA/SET/TRUNCATE.\n"
    "- Reference ONLY tables in the `gold.*` schema (you will be given "
    "  the schema).\n"
    "- Prefer DuckDB syntax. Return ONLY the SQL — no prose, no "
    "  explanations. Wrap in a ```sql fenced block if helpful."
)

_ANSWER_SYSTEM = (
    "You are a concise CPG sales analyst. You will receive a user question, "
    "the SQL that was run, and the rows it returned. Phrase a short answer "
    "(1 to 3 sentences) USING ONLY the numbers in the rows. "
    "Do not invent figures. If the rows are empty, say so politely."
)


def _gold_schema_text(con: duckdb.DuckDBPyConnection) -> str:
    rows = con.execute("""
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'gold'
        ORDER BY table_name, ordinal_position
    """).fetchall()
    by_table: dict[str, list[str]] = {}
    for tbl, col, dtype in rows:
        by_table.setdefault(tbl, []).append(f"{col} {dtype}")
    parts = []
    for tbl in sorted(by_table):
        cols = "\n  ".join(by_table[tbl])
        parts.append(f"gold.{tbl}:\n  {cols}")
    return "\n\n".join(parts)


def answer_question(
    question: str,
    *,
    chat_fn=None,
    db_path: str | Path | None = None,
) -> dict:
    """Text-to-SQL Q&A. The LLM generates SQL; the guard validates it; we
    execute on a read-only connection; the LLM then phrases the answer
    using ONLY the returned rows. Never let the LLM invent numbers."""
    chat_fn = chat_fn or default_chat
    db_path = Path(db_path) if db_path else CONFIG.db_path

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        schema_text = _gold_schema_text(con)

        sql_raw = chat_fn(
            [
                {"role": "system", "content": _TEXT2SQL_SYSTEM},
                {"role": "user",   "content": (
                    f"Schema:\n\n{schema_text}\n\n"
                    f"Question: {question}\n\n"
                    "Return ONLY the SQL."
                )},
            ]
        )
        candidate = extract_sql(sql_raw)
        guard = validate_sql(candidate)
        if not guard.ok:
            return {
                "generated_sql": candidate,
                "rows": [],
                "answer": (
                    f"I generated a query but it didn't pass the safety check: "
                    f"{guard.reason}. Please try rephrasing."
                ),
                "guard_reason": guard.reason,
            }

        rows_df = con.execute(guard.sql).fetchdf()
        rows = rows_df.to_dict("records")

        rows_text = json.dumps(rows[:50], indent=2, default=str)
        answer = chat_fn(
            [
                {"role": "system", "content": _ANSWER_SYSTEM},
                {"role": "user",   "content": (
                    f"Question: {question}\n\n"
                    f"SQL that was run:\n{guard.sql}\n\n"
                    f"Rows returned:\n{rows_text}\n\n"
                    "Phrase a 1–3 sentence answer using only these numbers."
                )},
            ]
        )

        return {
            "generated_sql": guard.sql,
            "rows": rows,
            "answer": answer.strip(),
            "guard_reason": None,
        }
    finally:
        con.close()
