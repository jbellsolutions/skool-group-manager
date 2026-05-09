"""
tools/model_client.py — LLM client with Anthropic-first, OpenAI fallback.

Ported from the SuperAgent skool_group_hermes.py model call pattern.
Provides a single async interface for all agent LLM calls.

Usage:
    from skool_manager.tools.model_client import complete, complete_with_system

    response = await complete(prompt="Write a welcome DM for John Doe.")
    response = await complete_with_system(
        system="You are Xander...",
        prompt="Write a Skool post about AI productivity.",
    )
"""

from __future__ import annotations

import os
from typing import Any


# ---------------------------------------------------------------------------
# Model selection
# ---------------------------------------------------------------------------

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-5"
DEFAULT_OPENAI_MODEL = "gpt-4o"
DEFAULT_MAX_TOKENS = 2048


def _get_provider() -> str:
    """Determine which LLM provider to use based on available API keys."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    raise RuntimeError(
        "No LLM API key found. Set ANTHROPIC_API_KEY or OPENAI_API_KEY."
    )


# ---------------------------------------------------------------------------
# Core completion function
# ---------------------------------------------------------------------------


async def complete(
    prompt: str,
    system: str | None = None,
    model: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float = 0.7,
) -> str:
    """Send a completion request. Returns the text response.

    Anthropic is attempted first; falls back to OpenAI if Anthropic key missing.
    """
    provider = _get_provider()

    if provider == "anthropic":
        return await _complete_anthropic(
            prompt=prompt,
            system=system,
            model=model or DEFAULT_ANTHROPIC_MODEL,
            max_tokens=max_tokens,
            temperature=temperature,
        )
    else:
        return await _complete_openai(
            prompt=prompt,
            system=system,
            model=model or DEFAULT_OPENAI_MODEL,
            max_tokens=max_tokens,
            temperature=temperature,
        )


async def complete_with_system(
    system: str,
    prompt: str,
    model: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float = 0.7,
) -> str:
    """Convenience wrapper — same as complete() with system always provided."""
    return await complete(
        prompt=prompt,
        system=system,
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
    )


# ---------------------------------------------------------------------------
# Anthropic implementation
# ---------------------------------------------------------------------------


async def _complete_anthropic(
    prompt: str,
    system: str | None,
    model: str,
    max_tokens: int,
    temperature: float,
) -> str:
    import anthropic

    client = anthropic.AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system

    # temperature not supported on Claude thinking models — add cautiously
    if temperature != 1.0:
        kwargs["temperature"] = temperature

    response = await client.messages.create(**kwargs)
    return response.content[0].text


# ---------------------------------------------------------------------------
# OpenAI implementation
# ---------------------------------------------------------------------------


async def _complete_openai(
    prompt: str,
    system: str | None,
    model: str,
    max_tokens: int,
    temperature: float,
) -> str:
    import openai

    client = openai.AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])

    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    response = await client.chat.completions.create(
        model=model,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    return response.choices[0].message.content or ""


# ---------------------------------------------------------------------------
# Structured extraction helper
# ---------------------------------------------------------------------------


async def complete_json(
    prompt: str,
    system: str | None = None,
    model: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> Any:
    """Request a JSON response and parse it.

    Wraps the prompt with JSON-output instructions if system is provided.
    Falls back to returning the raw string if JSON parsing fails.
    """
    import json

    json_system = (system or "") + "\n\nRespond with valid JSON only. No markdown code blocks."

    raw = await complete(
        prompt=prompt,
        system=json_system.strip(),
        model=model,
        max_tokens=max_tokens,
        temperature=0.2,   # Low temperature for structured output
    )

    # Strip markdown code blocks if model added them anyway
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        raw = "\n".join(lines[1:-1]) if lines[-1] == "```" else "\n".join(lines[1:])

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw
