"""Thin LLM client wrapper.

Supports two providers via a single seam:

- **Gemini** (preferred when `GEMINI_API_KEY` is set) — reached via Google's
  OpenAI-compatible endpoint at
  `https://generativelanguage.googleapis.com/v1beta/openai/`. Default model:
  `gemini-2.0-flash` (override with `GEMINI_MODEL`). No new SDK needed; the
  `openai` Python client speaks this endpoint unchanged.
- **OpenAI** (fall-back when `GEMINI_API_KEY` is absent and
  `OPENAI_API_KEY` is set). Default model: `gpt-4o-mini` (override with
  `OPENAI_MODEL`).

Two reasons this is its own module:

1. Importing this file must NEVER make a network call. The SDK import is
   deferred until `get_client()` is actually invoked.
2. `chat()` is the **single seam** the rest of the package calls. Tests
   inject a stub via `chat_fn=` on the public entry points — no module
   globals get monkeypatched.

Keys + model are read from the process environment on every call so test
fixtures can `monkeypatch.setenv` / `delenv` between tests without
reloading any module.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

# Gemini's OpenAI-compatible endpoint — see
# https://ai.google.dev/gemini-api/docs/openai
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GEMINI_DEFAULT_MODEL = "gemini-flash-lite-latest"

OPENAI_DEFAULT_MODEL = "gpt-4o-mini"

# Kept for backwards compat with tests / docs that import DEFAULT_MODEL.
DEFAULT_MODEL = OPENAI_DEFAULT_MODEL

DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TOKENS = 600


def _active_provider() -> tuple[str, str, str | None, str]:
    """Pick provider based on env. Returns (name, key, base_url, model)."""
    gemini_key = os.environ.get("GEMINI_API_KEY")
    openai_key = os.environ.get("OPENAI_API_KEY")

    if gemini_key:
        model = os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL
        return "gemini", gemini_key, GEMINI_BASE_URL, model
    if openai_key:
        model = os.environ.get("OPENAI_MODEL") or OPENAI_DEFAULT_MODEL
        return "openai", openai_key, None, model
    return "none", "", None, ""


def _resolved_model(override: str | None = None) -> str:
    if override:
        return override
    _, _, _, model = _active_provider()
    return model or OPENAI_DEFAULT_MODEL


def get_client():
    """Return an `openai.OpenAI`-compatible client targeting Gemini or OpenAI.
    Raise a friendly RuntimeError if no key is set — never a bare traceback
    from inside the SDK."""
    provider, key, base_url, _ = _active_provider()
    if provider == "none":
        raise RuntimeError(
            "No LLM key set. Add GEMINI_API_KEY (preferred) or "
            "OPENAI_API_KEY to .env (or your environment). The insights/ "
            "slice cannot run without one."
        )
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover — pinned in requirements.txt
        raise RuntimeError(
            "openai package not installed. Run `pip install -r requirements.txt`."
        ) from exc

    kwargs: dict = {"api_key": key}
    if base_url:
        kwargs["base_url"] = base_url
    log.debug("LLM provider=%s base_url=%s", provider, base_url)
    return OpenAI(**kwargs)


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
