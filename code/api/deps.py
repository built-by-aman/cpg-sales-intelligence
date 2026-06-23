"""FastAPI dependency seams.

`get_db_path` and `get_chat_fn` are the two seams tests override via
`app.dependency_overrides` so the API can run against a test warehouse
and a stub LLM without touching any module-level globals.
"""

from __future__ import annotations

from pathlib import Path

from config import CONFIG
from insights.client import chat as default_chat


def get_db_path() -> Path:
    """Default warehouse location. Tests override to point at a tmp file."""
    return Path(CONFIG.db_path)


def get_chat_fn():
    """Default LLM chat function. Tests override with a no-network stub."""
    return default_chat
