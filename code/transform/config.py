"""Silver-layer configuration: FX, date window, state-normalization map."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

# repo_root/code/transform/config.py → repo_root
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = REPO_ROOT / "data" / "warehouse.duckdb"

UNKNOWN_SKU = "UNKNOWN"

# Dirty state strings → canonical 2-letter codes. The keys are lower-cased,
# trimmed forms; the lookup expression normalises the input before matching.
# Identity for already-canonical 2-letter codes happens via the ELSE branch
# (UPPER + TRIM) in the SQL CASE; only the *dirty* variants need entries here.
STATE_NORMALIZATION: dict[str, str] = {
    "california": "CA", "calif.":  "CA", "calif":  "CA", "ca": "CA",
    "new york":   "NY", "n.y.":    "NY", "ny":     "NY",
    "texas":      "TX", "tex.":    "TX", "tex":    "TX", "tx": "TX",
    "florida":    "FL", "fla.":    "FL", "fla":    "FL", "fl": "FL",
}


@dataclass(frozen=True)
class SilverConfig:
    # Simplification: a single time-invariant rate. Real rates fluctuate
    # daily; the extension point is recorded in ADR 0002 and the design doc.
    fx_eur_to_usd: float = 1.0870

    # Generation window — used to break date-parse ambiguity in invoice_date.
    # Anything that parses to a date inside [window_lo, window_hi] beats an
    # interpretation that lands outside.
    window_lo: date = field(default_factory=lambda: date(2024, 6, 1))
    window_hi: date = field(default_factory=lambda: date(2026, 5, 31))

    def with_overrides(self, **kw) -> SilverConfig:
        return replace(self, **kw)
