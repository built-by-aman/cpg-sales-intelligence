"""Top-level application configuration loaded from environment + .env.

This is the single source of truth for ENV-driven settings (secrets, paths,
FX rate). Per-module configs (`data_gen.config`, `transform.config`) continue
to hold their own defaults but can be overridden via the env keys here.

Read order, lowest precedence first:
1. Hard-coded defaults in `AppConfig`.
2. `.env` at the repo root (loaded once at import via `python-dotenv`).
3. Process environment (always wins).

NEVER write secrets into code. The `.env` file is gitignored;
`.env.example` is the committed template.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]

# Load .env once at import. We pin to the repo root rather than relying on
# CWD-walking so behaviour is identical from CLI, tests, and Docker.
load_dotenv(REPO_ROOT / ".env", override=False)


@dataclass(frozen=True)
class AppConfig:
    """Runtime config snapshot. Constructed once via `from_env()`."""

    # LLM provider key — used by the upcoming `insights/` slice.
    # When None, downstream code that needs the LLM must fail loudly
    # (no silent fall-back to a stub).
    openai_api_key: str | None = None

    # Paths
    db_path: Path = REPO_ROOT / "data" / "warehouse.duckdb"
    raw_dir: Path = REPO_ROOT / "data" / "raw"

    # FX simplification — used by the silver transform; recorded here so a
    # rate change is one env var away.
    fx_eur_to_usd: float = 1.0870

    @classmethod
    def from_env(cls) -> AppConfig:
        return cls(
            openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
            db_path=Path(os.environ.get(
                "WAREHOUSE_DB", REPO_ROOT / "data" / "warehouse.duckdb"
            )),
            raw_dir=Path(os.environ.get(
                "RAW_DIR", REPO_ROOT / "data" / "raw"
            )),
            fx_eur_to_usd=float(os.environ.get("FX_EUR_TO_USD", "1.0870")),
        )

    def require_openai_key(self) -> str:
        """Return the key or raise. Call from any module that needs the LLM."""
        if not self.openai_api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Copy .env.example to .env and "
                "add your key, or export OPENAI_API_KEY in the environment."
            )
        return self.openai_api_key


# Module-level singleton — import this from elsewhere.
CONFIG: AppConfig = AppConfig.from_env()
