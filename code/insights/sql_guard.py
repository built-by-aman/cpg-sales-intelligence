"""Validate LLM-generated SQL before execution.

Rules (every check must pass — defense in depth):

1. **Single statement.** No semicolons after stripping the trailing one.
2. **SELECT only.** Parsed via `sqlglot` (DuckDB dialect). Root must be a
   `Select` expression.
3. **No forbidden keywords** anywhere in the comment-stripped SQL:
   `INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, ATTACH, DETACH, COPY,
   PRAGMA, SET, TRUNCATE, GRANT, REVOKE, EXECUTE, VACUUM, REPLACE`.
4. **Schema scope.** Every table reference must live in `gold.*`.
   CTE aliases are allowed (they don't reference real tables).
5. **Auto-LIMIT.** If no `LIMIT` clause is present, append `LIMIT 1000`.

`validate_sql(raw)` returns a `GuardResult(ok, sql, reason)`. On success,
`sql` is the cleaned text (LIMIT injected if needed) ready to execute.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import sqlglot
import sqlglot.expressions as exp

FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE",
    "ATTACH", "DETACH", "COPY", "PRAGMA", "SET", "TRUNCATE",
    "GRANT", "REVOKE", "EXECUTE", "VACUUM", "REPLACE",
)

ALLOWED_SCHEMA = "gold"
DEFAULT_LIMIT = 1000


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    sql: str
    reason: str = ""


def _strip_comments(sql: str) -> str:
    """Remove SQL comments so a banned keyword hidden in a comment doesn't
    trigger a false rejection AND can't sneak past the keyword scanner."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return sql


def extract_sql(text: str) -> str:
    """Pull a SQL statement out of a free-form LLM response.

    Handles markdown fences and surrounding prose. Returns the cleaned
    SQL string (NOT validated — pass into `validate_sql` next).
    """
    if text is None:
        return ""
    text = text.strip()
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return text


def validate_sql(raw_sql: str) -> GuardResult:
    """Validate `raw_sql`. On success returns OK + cleaned SQL with LIMIT."""
    if not raw_sql or not raw_sql.strip():
        return GuardResult(False, "", "empty SQL")

    # Trim trailing semicolon if present (most LLMs add one) before
    # checking for embedded statements.
    sql = raw_sql.strip().rstrip(";").strip()

    if ";" in sql:
        return GuardResult(False, sql, "multiple statements detected (embedded ';')")

    stripped = _strip_comments(sql)

    upper = stripped.upper()
    for kw in FORBIDDEN_KEYWORDS:
        if re.search(rf"\b{kw}\b", upper):
            return GuardResult(False, sql, f"forbidden keyword: {kw}")

    try:
        parsed = sqlglot.parse_one(sql, read="duckdb")
    except Exception as exc:
        return GuardResult(False, sql, f"unparseable SQL: {exc}")

    if parsed is None:
        return GuardResult(False, sql, "could not parse SQL")

    if not isinstance(parsed, exp.Select):
        return GuardResult(False, sql, f"only SELECT is allowed (got {type(parsed).__name__})")

    cte_names = {c.alias_or_name.lower() for c in parsed.find_all(exp.CTE)}

    for t in parsed.find_all(exp.Table):
        tname = t.name.lower()
        if tname in cte_names:
            continue  # CTE reference, allowed
        db = t.args.get("db")
        if db is None:
            return GuardResult(False, sql, f"unqualified table `{t.name}` (must be `gold.<table>`)")
        if db.name.lower() != ALLOWED_SCHEMA:
            return GuardResult(False, sql, f"table reference outside `{ALLOWED_SCHEMA}.*`: {db.name}.{t.name}")

    if not parsed.args.get("limit"):
        sql_out = f"{sql}\nLIMIT {DEFAULT_LIMIT}"
        return GuardResult(True, sql_out)

    return GuardResult(True, sql)
