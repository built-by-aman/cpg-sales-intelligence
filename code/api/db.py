"""Read-only DuckDB connection helper + JSON-safe rows converter.

The API never writes to the warehouse — every connection opened here is
`read_only=True`. Connections are short-lived: one per request, closed in
a `finally`. DuckDB read-only connections are cheap to open and support
concurrent access from multiple processes / threads.

`df_to_records()` exists because pandas DataFrames coming back from
DuckDB carry numpy scalars, Decimals, Timestamps, and NaN — none of
which round-trip cleanly through `pydantic` / JSON. Going through
`DataFrame.to_json(orient='records')` collapses them all to native
Python types and renders NaN as `null` (correct JSON semantics).
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd


@contextmanager
def read_only_connection(db_path: str | Path):
    """Yield a read-only DuckDB connection; always close it."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        yield con
    finally:
        con.close()


def df_to_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Convert a DataFrame to a JSON-safe list of dicts.

    Uses pandas' built-in JSON encoder so numpy scalars / Decimal /
    Timestamp / NaN all become native Python types or `None`.
    """
    if df.empty:
        return []
    return json.loads(df.to_json(orient="records", date_format="iso"))
