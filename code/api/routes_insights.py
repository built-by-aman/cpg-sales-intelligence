"""LLM-narrated insights routes.

Both endpoints inject the chat function via `Depends(get_chat_fn)` so
tests can override the LLM client (`app.dependency_overrides[get_chat_fn]
= lambda: fake_chat`) without monkeypatching module globals.

Default `get_chat_fn` returns the real OpenAI `chat` from
`code/insights/client.py`. The LLM is never called from a test in CI.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends

from insights import answer_question, summarize_trends

from .deps import get_chat_fn, get_db_path
from .models import AskRequest, AskResponse, NarrateRequest, NarrateResponse

router = APIRouter(prefix="/insights", tags=["insights"])


def _llm_error_message(exc: Exception) -> str:
    """Translate an LLM SDK / network exception into one user-facing line."""
    name = type(exc).__name__
    msg = str(exc)
    # Identify the active provider so the message names the right thing.
    from insights.client import _active_provider
    provider = _active_provider()[0]  # 'gemini' | 'openai' | 'none'
    pretty = {"gemini": "Gemini", "openai": "OpenAI"}.get(provider, "the LLM")
    billing = {
        "gemini": "https://aistudio.google.com/app/apikey",
        "openai": "https://platform.openai.com/settings/organization/billing",
    }.get(provider, "your provider dashboard")

    if "insufficient_quota" in msg or "quota" in msg.lower():
        return (f"LLM unavailable: the configured {pretty} project is out of "
                f"quota. Check / add billing at {billing}.")
    if "AuthenticationError" in name or "invalid_api_key" in msg.lower():
        return (f"LLM unavailable: the {pretty} API key is missing or invalid. "
                f"Check your .env file.")
    if "RateLimitError" in name:
        return f"LLM unavailable: rate-limited by {pretty}. Try again shortly. ({msg})"
    if "APIConnectionError" in name or "Connection" in name:
        return f"LLM unavailable: could not reach {pretty}. ({msg})"
    return f"LLM unavailable ({pretty}): {name}. ({msg})"


@router.post("/narrate", response_model=NarrateResponse)
def narrate(
    req: NarrateRequest,
    db_path: Path = Depends(get_db_path),
    chat_fn = Depends(get_chat_fn),
) -> NarrateResponse:
    # `summarize_trends` computes its own numeric context in SQL over gold;
    # only the numbers go to the LLM. The route just plumbs the seams.
    try:
        result = summarize_trends(
            req.filters,
            chat_fn=chat_fn,
            db_path=db_path,
        )
    except Exception as exc:  # noqa: BLE001 — surface upstream LLM failures
        # Numeric context is already computable — but we promised both
        # `prose` and `numbers_used`. Recompute the numbers so the user
        # still gets the deterministic half of the response.
        import duckdb

        from insights import compute_summary_context
        con = duckdb.connect(str(db_path), read_only=True)
        try:
            numbers = compute_summary_context(con, req.filters)
        finally:
            con.close()
        return NarrateResponse(
            prose=_llm_error_message(exc),
            numbers_used=numbers,
        )
    return NarrateResponse(**result)


@router.post("/ask", response_model=AskResponse)
def ask(
    req: AskRequest,
    db_path: Path = Depends(get_db_path),
    chat_fn = Depends(get_chat_fn),
) -> AskResponse:
    try:
        result = answer_question(
            req.question,
            chat_fn=chat_fn,
            db_path=db_path,
        )
    except Exception as exc:  # noqa: BLE001 — surface upstream LLM failures
        return AskResponse(
            generated_sql="",
            rows=[],
            answer=_llm_error_message(exc),
            guard_reason=f"upstream_error:{type(exc).__name__}",
        )
    return AskResponse(**result)
