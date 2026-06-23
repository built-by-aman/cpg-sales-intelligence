"""LLM-narrated insights over `gold.*`. OpenAI provider; key read from env."""

from .client import DEFAULT_MODEL, chat, get_client
from .insights import answer_question, compute_summary_context, summarize_trends
from .sql_guard import (
    ALLOWED_SCHEMA,
    DEFAULT_LIMIT,
    FORBIDDEN_KEYWORDS,
    GuardResult,
    extract_sql,
    validate_sql,
)

__all__ = [
    "summarize_trends",
    "answer_question",
    "compute_summary_context",
    # client
    "chat",
    "get_client",
    "DEFAULT_MODEL",
    # guard
    "validate_sql",
    "extract_sql",
    "GuardResult",
    "FORBIDDEN_KEYWORDS",
    "ALLOWED_SCHEMA",
    "DEFAULT_LIMIT",
]
