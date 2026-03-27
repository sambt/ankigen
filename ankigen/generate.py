"""Flashcard generation using Claude Code CLI, Claude API, or OpenRouter."""

from __future__ import annotations

import json
import re

from .llm import call_llm, LLMResponse, GENERATORS
from .models import Card, CardSet, CardType
from .prompts import get_system_prompt, build_user_prompt


def convert_math_delimiters(text: str) -> str:
    r"""Convert $...$ and $$...$$ to Anki MathJax delimiters \(...\) and \[...\]."""
    # Display math first ($$...$$) → \[...\]
    text = re.sub(r'\$\$(.+?)\$\$', r'\\[\1\\]', text, flags=re.DOTALL)
    # Inline math ($...$) → \(...\)  — but not \$ escaped dollars
    text = re.sub(r'(?<!\\)\$(.+?)(?<!\\)\$', r'\\(\1\\)', text)
    return text


def parse_cards_json(raw: str) -> list[dict]:
    """Extract and parse JSON array from an LLM response.

    Falls back to recovering complete objects from a truncated array.
    """
    raw = raw.strip()

    # Try direct parse
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return data
    except json.JSONDecodeError:
        pass

    # Try to find a complete JSON array in the response (LLM may wrap in markdown fences)
    match = re.search(r'\[.*\]', raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    # Try to recover complete objects from a truncated array
    recovered = _recover_partial_json_array(raw)
    if recovered:
        return recovered

    raise ValueError(f"Could not parse JSON from LLM response. Raw output:\n{raw[:500]}")


def _recover_partial_json_array(raw: str) -> list[dict]:
    """Recover complete JSON objects from a truncated JSON array.

    When the LLM hits the token limit, the response often looks like:
        [{"type": "basic", ...}, {"type": "cloze", ...}, {"type": "bas
    This finds all complete objects before the truncation point.
    """
    # Find the opening bracket
    start = raw.find("[")
    if start == -1:
        return []

    text = raw[start + 1:]
    objects = []
    depth = 0
    obj_start = None

    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                obj_start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and obj_start is not None:
                candidate = text[obj_start:i + 1]
                try:
                    obj = json.loads(candidate)
                    objects.append(obj)
                except json.JSONDecodeError:
                    pass
                obj_start = None

    return objects


def _raw_items_to_cards(cards_data: list[dict], source: str) -> list[Card]:
    """Convert raw JSON dicts into Card objects with math delimiter conversion."""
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
    return cards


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
        A CardSet with generated cards. Check card_set.truncated to see if
        the response was cut off (some cards may have been lost).
    """
    user_prompt = build_user_prompt(content, instructions, existing_tags)
    system_prompt = get_system_prompt(mode)

    response: LLMResponse = call_llm(
        prompt=user_prompt,
        system_prompt=system_prompt,
        generator=generator,
        model=model,
    )

    cards_data = parse_cards_json(response.text)
    cards = _raw_items_to_cards(cards_data, source)

    return CardSet(
        cards=cards,
        source=source,
        instructions=instructions,
        deck=deck,
        truncated=response.truncated,
    )
