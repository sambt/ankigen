"""Shared LLM backend dispatch for all generation tasks."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass

GENERATORS = ("claude-code", "claude-api", "openrouter")

# Default models — single source of truth
DEFAULT_CLAUDE_MODEL = "claude-sonnet-4-20250514"
DEFAULT_OPENROUTER_MODEL = "anthropic/claude-sonnet-4"

# Token budget — high enough to avoid truncation on large card sets / study guides
MAX_TOKENS = 65_536


@dataclass
class LLMResponse:
    """Raw LLM response with truncation metadata."""

    text: str
    truncated: bool


# ---------------------------------------------------------------------------
# Backend: Claude Code CLI
# ---------------------------------------------------------------------------

def _call_claude_code(prompt: str, system_prompt: str | None = None) -> LLMResponse:
    """Generate via `claude -p` subprocess.

    Claude Code CLI doesn't separate system/user prompts, so we prepend the
    system prompt to the user prompt when provided.
    """
    if system_prompt:
        full_prompt = system_prompt + "\n\n---\n\n" + prompt
    else:
        full_prompt = prompt

    result = subprocess.run(
        ["claude", "-p", "--output-format", "json"],
        input=full_prompt,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Claude CLI failed (exit {result.returncode}):\n{result.stderr}")

    raw_output = result.stdout.strip()
    try:
        wrapper = json.loads(raw_output)
        if isinstance(wrapper, dict) and "result" in wrapper:
            return LLMResponse(text=wrapper["result"], truncated=False)
    except json.JSONDecodeError:
        pass
    return LLMResponse(text=raw_output, truncated=False)


# ---------------------------------------------------------------------------
# Backend: Claude API (direct) — uses anthropic SDK
# ---------------------------------------------------------------------------

def _call_claude_api(
    prompt: str,
    system_prompt: str,
    model: str | None = None,
) -> LLMResponse:
    """Generate via the Anthropic API directly.

    Requires ANTHROPIC_API_KEY environment variable.
    """
    import anthropic

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY environment variable is not set.")

    model = model or DEFAULT_CLAUDE_MODEL
    client = anthropic.Anthropic(api_key=api_key)

    message = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        messages=[{"role": "user", "content": prompt}],
    )

    truncated = message.stop_reason == "max_tokens"
    return LLMResponse(text=message.content[0].text, truncated=truncated)


# ---------------------------------------------------------------------------
# Backend: OpenRouter (any model) — uses openai SDK
# ---------------------------------------------------------------------------

def _call_openrouter(
    prompt: str,
    system_prompt: str,
    model: str | None = None,
) -> LLMResponse:
    """Generate via OpenRouter's OpenAI-compatible API.

    Requires OPENROUTER_KEY environment variable.
    """
    from openai import OpenAI

    api_key = os.environ.get("OPENROUTER_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_KEY environment variable is not set.")

    model = model or DEFAULT_OPENROUTER_MODEL
    client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=api_key)

    response = client.chat.completions.create(
        model=model,
        max_tokens=MAX_TOKENS,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
    )

    truncated = response.choices[0].finish_reason == "length"
    return LLMResponse(
        text=response.choices[0].message.content,
        truncated=truncated,
    )


# ---------------------------------------------------------------------------
# Unified dispatch
# ---------------------------------------------------------------------------

def call_llm(
    prompt: str,
    system_prompt: str,
    generator: str = "claude-code",
    model: str | None = None,
) -> LLMResponse:
    """Call an LLM backend and return the response with truncation info.

    Args:
        prompt: The user prompt.
        system_prompt: The system prompt.
        generator: Backend — "claude-code", "claude-api", or "openrouter".
        model: Model override (for claude-api and openrouter backends).

    Returns:
        An LLMResponse with the generated text and truncation status.
    """
    if generator == "claude-code":
        return _call_claude_code(prompt, system_prompt)
    elif generator == "claude-api":
        return _call_claude_api(prompt, system_prompt, model)
    elif generator == "openrouter":
        return _call_openrouter(prompt, system_prompt, model)
    else:
        raise ValueError(
            f"Unknown generator: {generator}. Choose from: {', '.join(GENERATORS)}"
        )
