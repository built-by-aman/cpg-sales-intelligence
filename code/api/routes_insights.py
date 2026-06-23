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


@router.post("/narrate", response_model=NarrateResponse)
def narrate(
    req: NarrateRequest,
    db_path: Path = Depends(get_db_path),
    chat_fn = Depends(get_chat_fn),
) -> NarrateResponse:
    # `summarize_trends` computes its own numeric context in SQL over gold;
    # only the numbers go to the LLM. The route just plumbs the seams.
    result = summarize_trends(
        req.filters,
        chat_fn=chat_fn,
        db_path=db_path,
    )
    return NarrateResponse(**result)


@router.post("/ask", response_model=AskResponse)
def ask(
    req: AskRequest,
    db_path: Path = Depends(get_db_path),
    chat_fn = Depends(get_chat_fn),
) -> AskResponse:
    result = answer_question(
        req.question,
        chat_fn=chat_fn,
        db_path=db_path,
    )
    return AskResponse(**result)
