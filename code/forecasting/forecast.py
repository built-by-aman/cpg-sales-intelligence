"""Forecasting: predict monthly revenue per (metric_type, category, region).

Two models:

- **Seasonal-naive baseline.** `pred(M) = actual(M - 12 months)`. Falls back
  to the last observed value when a 12-month lookback isn't available.

- **Pooled linear regression** (the challenger). One scikit-learn
  `LinearRegression` is trained across ALL series. Features per
  `(series, month)`:
    * `t` — shared time index across series (months from the panel's earliest
      observation), giving the model a global trend.
    * month-of-year one-hot (11 dummies) — additive seasonality.
    * `category`, `region`, `metric_type` one-hot — series-level intercepts.

  Pooling matters: each individual `(category, region, metric_type)` series
  has only ~24 monthly observations — not enough to fit a per-series model
  reliably. Sharing the time and seasonality coefficients across series
  lets the model learn from the whole panel.

The backtest holds out the last `HOLDOUT_MONTHS` months, predicts both
models, computes MAPE per series and overall. Then both models are refit on
the FULL history and project `FORECAST_HORIZON` months ahead. Forecast bands
are `pred × (1 ± per-series MAPE)`, lower-clipped to 0.

Outputs (idempotent — dropped + recreated each run):

- `gold.forecast(metric_type, category, region, forecast_month,
                 predicted_revenue_usd, model, lower, upper)`
- `gold.forecast_metrics(scope, model, mape)`  — `scope = 'overall'` plus
  one `'metric_type|category|region'` entry per series, per model.
"""

from __future__ import annotations

import logging
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

from config import CONFIG

log = logging.getLogger(__name__)

# Deterministic seed for any randomness (numpy operations downstream).
RANDOM_SEED: int = 20260623

HOLDOUT_MONTHS: int = 3
FORECAST_HORIZON: int = 6

# Series identifier columns.
SERIES_KEY: list[str] = ["metric_type", "category", "region"]


# ---------------------------------------------------------- public API


def build_forecast(db_path: str | Path = CONFIG.db_path) -> dict:
    """Backtest both models, refit, forecast 6 months ahead, write to gold."""
    db_path = Path(db_path)
    np.random.seed(RANDOM_SEED)

    con = duckdb.connect(str(db_path))
    try:
        panel = _load_monthly_panel(con)
        log.info(
            "forecasting panel: %d rows across %d series",
            len(panel),
            panel[SERIES_KEY].drop_duplicates().shape[0],
        )

        backtest = _backtest(panel)
        per_series_mape, overall_mape = _summarise_mape(backtest)

        forecasts = _refit_and_project(panel, per_series_mape)

        _write_forecast(con, forecasts)
        _write_metrics(con, overall_mape, per_series_mape)
        champion_summary = _build_champion(con)

        return {
            "panel_rows":       len(panel),
            "n_series":         panel[SERIES_KEY].drop_duplicates().shape[0],
            "holdout_months":   HOLDOUT_MONTHS,
            "forecast_horizon": FORECAST_HORIZON,
            "overall_mape":     overall_mape,
            "forecast_rows":    len(forecasts),
            "metrics_rows":     2 + per_series_mape.shape[0] * 2,  # overall × 2 + per-series × 2
            "champion":         champion_summary,
        }
    finally:
        con.close()


# ---------------------------------------------------------- panel + features


def _load_monthly_panel(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Build the (metric_type, category, region, month) panel from gold."""
    df = con.execute("""
        SELECT
            metric_type, category, region,
            year, month,
            SUM(revenue_usd) AS revenue_usd
        FROM gold.sales_by_category
        GROUP BY 1, 2, 3, 4, 5
    """).fetchdf()
    df["month_date"] = pd.to_datetime(
        df.assign(day=1)[["year", "month", "day"]]
    )
    df = (
        df.sort_values(SERIES_KEY + ["month_date"])
          .reset_index(drop=True)
    )
    df["revenue_usd"] = df["revenue_usd"].astype(float)
    return df


def _add_future_rows(
    df: pd.DataFrame, horizon: int
) -> pd.DataFrame:
    """Append `horizon` empty rows to each series for forecast generation."""
    extras = []
    for keys, grp in df.groupby(SERIES_KEY, sort=False):
        if isinstance(keys, str):
            keys = (keys,)
        last_date = grp["month_date"].max()
        for h in range(1, horizon + 1):
            next_date = last_date + pd.DateOffset(months=h)
            extras.append({
                **dict(zip(SERIES_KEY, keys, strict=True)),
                "year":        next_date.year,
                "month":       next_date.month,
                "month_date":  next_date,
                "revenue_usd": np.nan,
            })
    if not extras:
        return df
    return pd.concat(
        [df, pd.DataFrame(extras)], ignore_index=True
    ).sort_values(SERIES_KEY + ["month_date"]).reset_index(drop=True)


def _build_design_matrix(df: pd.DataFrame) -> pd.DataFrame:
    """Construct the LinReg design matrix used for both fit and predict.

    Shared time index `t` keeps the trend coefficient global across series;
    one-hot dummies on month / category / region / metric_type give per-cell
    intercepts. `drop_first=True` keeps the matrix rank-safe alongside an
    implicit LinearRegression intercept.
    """
    base = df["month_date"].min()
    t = (df["month_date"].dt.year - base.year) * 12 + (df["month_date"].dt.month - base.month)
    raw = df[["metric_type", "category", "region"]].copy()
    raw["month_oh"] = df["month"].astype(int)  # 1..12

    X = pd.get_dummies(
        raw,
        columns=["metric_type", "category", "region", "month_oh"],
        drop_first=True,
        dtype=float,
    )
    X["t"] = t.astype(float)
    return X


# -------------------------------------------------------- backtest models


def _seasonal_naive_predict(
    history: pd.DataFrame, targets: pd.DataFrame
) -> np.ndarray:
    """For each target (series, month_date), return actual(M-12) from history.

    Falls back to the series' last observed actual when no 12-month lookback
    exists (early data). Robust to series with <12 months because at least
    one observation is guaranteed.
    """
    preds = np.empty(len(targets), dtype=float)
    by_key: dict = {
        keys: grp.set_index("month_date")["revenue_usd"]
        for keys, grp in history.groupby(SERIES_KEY, sort=False)
    }
    for i, row in enumerate(targets.itertuples(index=False)):
        key = tuple(getattr(row, k) for k in SERIES_KEY)
        series = by_key.get(key)
        if series is None or len(series) == 0:
            preds[i] = 0.0
            continue
        lookback = row.month_date - pd.DateOffset(months=12)
        if lookback in series.index:
            preds[i] = float(series.loc[lookback])
        else:
            preds[i] = float(series.iloc[-1])
    return preds


def _fit_linreg(train: pd.DataFrame, X_train: pd.DataFrame) -> LinearRegression:
    model = LinearRegression()
    model.fit(X_train.values, train["revenue_usd"].values)
    return model


def _backtest(panel: pd.DataFrame) -> pd.DataFrame:
    """Per-series holdout of the last HOLDOUT_MONTHS observations.

    A global cutoff would silently exclude any series that ends earlier
    (e.g. orphan-SKU rows mapped to the UNKNOWN category appear in fewer
    recent months). Per-series holdout guarantees every series gets MAPE
    rows in `gold.forecast_metrics`.
    """
    panel = panel.copy()
    panel["_rank_from_end"] = (
        panel.groupby(SERIES_KEY)["month_date"]
             .rank(method="dense", ascending=False)
    )
    is_holdout = panel["_rank_from_end"] <= HOLDOUT_MONTHS
    train_df = panel.loc[~is_holdout].copy()
    test_df = panel.loc[is_holdout].copy()

    # Build a shared design matrix over train ∪ test so columns align.
    X_full = _build_design_matrix(panel)
    X_train = X_full.loc[train_df.index]
    X_test = X_full.loc[test_df.index]

    model = _fit_linreg(train_df, X_train)
    linreg_preds = model.predict(X_test.values)

    sn_preds = _seasonal_naive_predict(train_df, test_df)

    out = test_df[SERIES_KEY + ["month_date", "revenue_usd"]].copy()
    out["pred_linreg"] = linreg_preds
    out["pred_seasonal_naive"] = sn_preds
    return out.reset_index(drop=True)


def _mape(actual: np.ndarray, pred: np.ndarray) -> float:
    actual = np.asarray(actual, dtype=float)
    pred = np.asarray(pred, dtype=float)
    mask = np.abs(actual) > 1e-9
    if not mask.any():
        return float("nan")
    return float(np.mean(np.abs((actual[mask] - pred[mask]) / actual[mask])))


def _summarise_mape(
    backtest: pd.DataFrame,
) -> tuple[pd.DataFrame, dict[str, float]]:
    overall = {
        "linreg":          _mape(backtest["revenue_usd"], backtest["pred_linreg"]),
        "seasonal_naive":  _mape(backtest["revenue_usd"], backtest["pred_seasonal_naive"]),
    }
    rows = []
    for keys, grp in backtest.groupby(SERIES_KEY, sort=False):
        if isinstance(keys, str):
            keys = (keys,)
        actual = grp["revenue_usd"].values
        rows.append({
            **dict(zip(SERIES_KEY, keys, strict=True)),
            "mape_linreg":         _mape(actual, grp["pred_linreg"].values),
            "mape_seasonal_naive": _mape(actual, grp["pred_seasonal_naive"].values),
        })
    return pd.DataFrame(rows), overall


# ----------------------------------------------------- refit + forecast


def _refit_and_project(
    panel: pd.DataFrame, per_series_mape: pd.DataFrame
) -> pd.DataFrame:
    """Refit both models on the full panel; project FORECAST_HORIZON months."""
    extended = _add_future_rows(panel, FORECAST_HORIZON)
    X_full = _build_design_matrix(extended)

    is_actual = extended["revenue_usd"].notna()
    is_future = ~is_actual

    # LinReg trained on every actual row.
    model = _fit_linreg(extended.loc[is_actual], X_full.loc[is_actual])
    linreg_future = model.predict(X_full.loc[is_future].values)

    # Seasonal-naive trained on every actual row (history = all actuals).
    history_full = extended.loc[is_actual, SERIES_KEY + ["month_date", "revenue_usd"]]
    sn_future = _seasonal_naive_predict(history_full, extended.loc[is_future])

    future = extended.loc[is_future, SERIES_KEY + ["month_date"]].copy()
    future = future.rename(columns={"month_date": "forecast_month"})

    mape_lookup = per_series_mape.set_index(SERIES_KEY)

    def _row(model_name: str, preds: np.ndarray, col: str) -> pd.DataFrame:
        df = future.copy()
        df["predicted_revenue_usd"] = np.maximum(preds.astype(float), 0.0)
        df["model"] = model_name
        keys = list(zip(*(df[k] for k in SERIES_KEY), strict=True))
        mapes = np.array([
            float(mape_lookup.loc[k, col]) if k in mape_lookup.index else float("nan")
            for k in keys
        ])
        # NaN MAPE → ±50% band; never let the lower bound go below 0.
        mapes = np.where(np.isnan(mapes), 0.50, mapes)
        df["lower"] = np.maximum(df["predicted_revenue_usd"] * (1.0 - mapes), 0.0)
        df["upper"] = df["predicted_revenue_usd"] * (1.0 + mapes)
        return df

    return pd.concat(
        [
            _row("linreg",         linreg_future, "mape_linreg"),
            _row("seasonal_naive", sn_future,     "mape_seasonal_naive"),
        ],
        ignore_index=True,
    )


# ----------------------------------------------------- write to warehouse


def _write_forecast(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    con.register("_forecast_df", df)
    try:
        con.execute("DROP TABLE IF EXISTS gold.forecast")
        con.execute("""
            CREATE TABLE gold.forecast AS
            SELECT
                metric_type,
                category,
                region,
                forecast_month::DATE                 AS forecast_month,
                predicted_revenue_usd::DECIMAL(18, 4) AS predicted_revenue_usd,
                model,
                lower::DECIMAL(18, 4)                AS lower,
                upper::DECIMAL(18, 4)                AS upper
            FROM _forecast_df
        """)
    finally:
        con.unregister("_forecast_df")


def _write_metrics(
    con: duckdb.DuckDBPyConnection,
    overall: dict[str, float],
    per_series: pd.DataFrame,
) -> None:
    rows = [
        {"scope": "overall", "model": "linreg",         "mape": overall["linreg"]},
        {"scope": "overall", "model": "seasonal_naive", "mape": overall["seasonal_naive"]},
    ]
    for r in per_series.itertuples(index=False):
        scope = f"{r.metric_type}|{r.category}|{r.region}"
        rows.append({"scope": scope, "model": "linreg",         "mape": float(r.mape_linreg)})
        rows.append({"scope": scope, "model": "seasonal_naive", "mape": float(r.mape_seasonal_naive)})

    metrics_df = pd.DataFrame(rows)
    con.register("_metrics_df", metrics_df)
    try:
        con.execute("DROP TABLE IF EXISTS gold.forecast_metrics")
        con.execute("""
            CREATE TABLE gold.forecast_metrics AS
            SELECT
                scope,
                model,
                CAST(mape AS DECIMAL(10, 4)) AS mape
            FROM _metrics_df
        """)
    finally:
        con.unregister("_metrics_df")


# ----------------------------------------------------- champion selection


# Excluded from the served champion forecast — the orphan-SKU bucket from
# silver, not a real category. Listed here so the rule is explicit and
# changeable in one place.
EXCLUDED_CATEGORIES: tuple[str, ...] = ("UNKNOWN",)


def _build_champion(con: duckdb.DuckDBPyConnection) -> dict:
    """For each real series, pick the model with the lower backtest MAPE.

    The result lives in `gold.forecast_champion` — exactly the rows the
    API / dashboard / LLM should serve as "the forecast". One row per real
    (non-UNKNOWN) series × forecast month, tagged with the winning model
    and its per-series MAPE. Tie-break: `linreg` wins alphabetically (the
    deterministic choice; matters only if both MAPEs are identical).
    """
    excluded_sql = ", ".join(f"'{c}'" for c in EXCLUDED_CATEGORIES)
    con.execute(f"""
        DROP TABLE IF EXISTS gold.forecast_champion;
        CREATE TABLE gold.forecast_champion AS
        WITH per_series AS (
            SELECT
                SPLIT_PART(scope, '|', 1) AS metric_type,
                SPLIT_PART(scope, '|', 2) AS category,
                SPLIT_PART(scope, '|', 3) AS region,
                model,
                mape
            FROM gold.forecast_metrics
            WHERE scope <> 'overall'
        ),
        ranked AS (
            SELECT *,
                ROW_NUMBER() OVER (
                    PARTITION BY metric_type, category, region
                    ORDER BY mape ASC NULLS LAST, model ASC
                ) AS rn
            FROM per_series
            WHERE category NOT IN ({excluded_sql})
        ),
        winners AS (
            SELECT metric_type, category, region,
                   model AS champion_model,
                   mape  AS champion_mape
            FROM ranked WHERE rn = 1
        )
        SELECT
            f.metric_type,
            f.category,
            f.region,
            f.forecast_month,
            f.predicted_revenue_usd,
            w.champion_model,
            w.champion_mape,
            f.lower,
            f.upper
        FROM gold.forecast f
        JOIN winners w
          ON f.metric_type = w.metric_type
         AND f.category    = w.category
         AND f.region      = w.region
         AND f.model       = w.champion_model
    """)

    # Probe-style summary for the run report.
    counts = dict(con.execute("""
        SELECT champion_model, COUNT(DISTINCT (metric_type, category, region))
        FROM gold.forecast_champion
        GROUP BY 1
    """).fetchall())
    served_mape = con.execute("""
        SELECT AVG(champion_mape) FROM (
            SELECT DISTINCT metric_type, category, region, champion_mape
            FROM gold.forecast_champion
        )
    """).fetchone()[0]
    excluded_n = con.execute(f"""
        SELECT COUNT(DISTINCT (
            SPLIT_PART(scope, '|', 1),
            SPLIT_PART(scope, '|', 2),
            SPLIT_PART(scope, '|', 3)
        ))
        FROM gold.forecast_metrics
        WHERE scope <> 'overall'
          AND SPLIT_PART(scope, '|', 2) IN ({excluded_sql})
    """).fetchone()[0]

    return {
        "wins_by_model":  counts,
        "served_mape":    float(served_mape) if served_mape is not None else None,
        "excluded_series": int(excluded_n),
    }
