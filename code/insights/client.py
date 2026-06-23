"""Thin OpenAI client wrapper.

Two reasons this is its own module:

1. Importing this file must NEVER make a network call. The OpenAI SDK
   import is deferred until `get_client()` is actually invoked so the
   pipeline + tests can import `insights` without an API key set.
2. `chat()` is the **single seam** the rest of the package calls. Tests
   inject a stub by passing `chat_fn=...` into `summarize_trends()` or
   `answer_question()` — no monkeypatching of module globals required.

Key resolution: `OPENAI_API_KEY` is read from the process environment on
every call to `get_client()` so test fixtures can `monkeypatch.setenv` /
`delenv` between tests. Model defaults to `OPENAI_MODEL` env var (else
the constant below).
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TOKENS = 600


def _resolved_model(override: str | None = None) -> str:
    return override or os.environ.get("OPENAI_MODEL") or DEFAULT_MODEL


def get_client():
    """Return an `openai.OpenAI` client. Raise a friendly RuntimeError if
    no key is set — never a bare traceback from inside the SDK."""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Copy .env.example to .env and add "
            "your key, or export OPENAI_API_KEY in your environment. "
            "The insights/ slice cannot run without it."
        )
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover — pinned in requirements.txt
        raise RuntimeError(
            "openai package not installed. Run `pip install -r requirements.txt`."
        ) from exc
    return OpenAI(api_key=key)


def chat(
    messages: list[dict],
    *,
    model: str | None = None,
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> str:
    """Run a chat completion and return the assistant message text.

    Any module that wants to call the LLM goes through this function so
    tests can replace it with a stub via the `chat_fn=` parameter on the
    public entry points.
    """
    client = get_client()
    resp = client.chat.completions.create(
        model=_resolved_model(model),
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return resp.choices[0].message.content or ""
