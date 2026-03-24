"""Flashcard generation using Claude Code CLI, Claude API, or OpenRouter."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import requests as http_requests

from .models import Card, CardSet, CardType
from .prompts import get_system_prompt, build_generation_prompt, build_user_prompt

GENERATORS = ("claude-code", "claude-api", "openrouter")

# Default models
DEFAULT_CLAUDE_MODEL = "claude-sonnet-4-20250514"
DEFAULT_OPENROUTER_MODEL = "anthropic/claude-sonnet-4"


def convert_math_delimiters(text: str) -> str:
    r"""Convert $...$ and $$...$$ to Anki MathJax delimiters \(...\) and \[...\]."""
    # Display math first ($$...$$) → \[...\]
    text = re.sub(r'\$\$(.+?)\$\$', r'\\[\1\\]', text, flags=re.DOTALL)
    # Inline math ($...$) → \(...\)  — but not \$ escaped dollars
    text = re.sub(r'(?<!\\)\$(.+?)(?<!\\)\$', r'\\(\1\\)', text)
    return text


def parse_cards_json(raw: str) -> list[dict]:
    """Extract and parse JSON array from an LLM response."""
    raw = raw.strip()
    # Try direct parse
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return data
    except json.JSONDecodeError:
        pass

    # Try to find JSON array in the response (LLM may wrap in markdown fences)
    match = re.search(r'\[.*\]', raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    raise ValueError(f"Could not parse JSON from LLM response. Raw output:\n{raw[:500]}")


# ---------------------------------------------------------------------------
# Backend: Claude Code CLI
# ---------------------------------------------------------------------------

def _generate_claude_code(prompt: str) -> str:
    """Generate via `claude -p` subprocess."""
    result = subprocess.run(
        ["claude", "-p", "--output-format", "json"],
        input=prompt,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Claude CLI failed (exit {result.returncode}):\n{result.stderr}")

    raw_output = result.stdout.strip()
    try:
        wrapper = json.loads(raw_output)
        if isinstance(wrapper, dict) and "result" in wrapper:
            return wrapper["result"]
    except json.JSONDecodeError:
        pass
    return raw_output


# ---------------------------------------------------------------------------
# Backend: Claude API (direct)
# ---------------------------------------------------------------------------

def _generate_claude_api(
    prompt: str, model: str | None = None, mode: str = "comprehensive",
) -> str:
    """Generate via the Anthropic API directly.

    Requires ANTHROPIC_API_KEY environment variable.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY environment variable is not set.")

    model = model or DEFAULT_CLAUDE_MODEL

    resp = http_requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": 16384,
            "system": get_system_prompt(mode),
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=300,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["content"][0]["text"]


# ---------------------------------------------------------------------------
# Backend: OpenRouter (any model)
# ---------------------------------------------------------------------------

def _generate_openrouter(
    prompt: str, model: str | None = None, mode: str = "comprehensive",
) -> str:
    """Generate via OpenRouter's OpenAI-compatible API.

    Requires OPENROUTER_KEY environment variable.
    """
    api_key = os.environ.get("OPENROUTER_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_KEY environment variable is not set.")

    model = model or DEFAULT_OPENROUTER_MODEL

    resp = http_requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": 16384,
            "messages": [
                {"role": "system", "content": get_system_prompt(mode)},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=300,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

_BACKENDS = {
    "claude-code": _generate_claude_code,
    "claude-api": _generate_claude_api,
    "openrouter": _generate_openrouter,
}


def generate_cards(
    content: str,
    source: str = "",
    instructions: str = "",
    deck: str = "Default",
    existing_tags: list[str] | None = None,
    generator: str = "claude-code",
    model: str | None = None,
    mode: str = "comprehensive",
) -> CardSet:
    """Generate flashcards using the specified LLM backend.

    Args:
        content: Extracted text content from the source.
        source: Source identifier (file path or URL).
        instructions: Optional user instructions for generation.
        deck: Target Anki deck name.
        existing_tags: Existing tags in the deck to avoid duplicate topics.
        generator: LLM backend — "claude-code", "claude-api", or "openrouter".
        model: Model override (for claude-api and openrouter backends).
        mode: Generation mode — controls the type of cards produced.

    Returns:
        A CardSet with generated cards.
    """
    backend_fn = _BACKENDS.get(generator)
    if backend_fn is None:
        raise ValueError(f"Unknown generator: {generator}. Choose from: {', '.join(GENERATORS)}")

    if generator == "claude-code":
        # Claude Code CLI gets the full prompt (system + user combined)
        full_prompt = build_generation_prompt(content, instructions, existing_tags, mode)
        raw_text = backend_fn(full_prompt)
    else:
        # API backends get the user prompt only (system prompt sent separately)
        user_prompt = build_user_prompt(content, instructions, existing_tags)
        raw_text = backend_fn(user_prompt, model, mode)

    cards_data = parse_cards_json(raw_text)

    cards = []
    for item in cards_data:
        card_type = CardType(item.get("type", "basic"))
        card = Card(
            type=card_type,
            front=convert_math_delimiters(item.get("front", "")),
            back=convert_math_delimiters(item.get("back", "")),
            cloze_text=convert_math_delimiters(item.get("cloze_text", "")),
            tags=item.get("tags", []),
            source=source,
        )
        cards.append(card)

    return CardSet(
        cards=cards,
        source=source,
        instructions=instructions,
        deck=deck,
    )
