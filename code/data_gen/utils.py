"""Small helpers shared across the generator."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta


def month_minus(d: date, n: int) -> date:
    """First-of-month `n` months before `d`. `n` may be negative to step forward."""
    y, m = d.year, d.month - n
    while m <= 0:
        m += 12
        y -= 1
    while m > 12:
        m -= 12
        y += 1
    return date(y, m, 1)


def days_in_month(d: date) -> int:
    return monthrange(d.year, d.month)[1]


def first_monday_on_or_after(d: date) -> date:
    return d + timedelta(days=(-d.weekday()) % 7)


def mondays_between(start: date, end: date) -> list[date]:
    """Inclusive list of Mondays from `start` to `end`."""
    out = []
    d = first_monday_on_or_after(start)
    while d <= end:
        out.append(d)
        d += timedelta(days=7)
    return out


def format_date_mixed(d: date, rng) -> str:
    """Format `d` with a randomly chosen format. Used for invoice_date dirtying."""
    fmts = ["%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%d.%m.%Y"]
    weights = [0.60, 0.20, 0.15, 0.05]
    fmt = fmts[int(rng.choice(len(fmts), p=weights))]
    return d.strftime(fmt)
