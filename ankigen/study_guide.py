"""Markdown study-guide generation using Claude Code CLI, Claude API, or OpenRouter."""

from __future__ import annotations

from .llm import call_llm
from .models import ExtractedDocument, StudyGuide
from .study_guide_prompts import (
    build_study_guide_user_prompt,
    get_study_guide_system_prompt,
)


def _normalize_study_guide_markdown(text: str) -> str:
    """Trim wrapper fences if the model returns fenced markdown."""
    text = text.strip()
    if text.startswith("```markdown"):
        text = text[len("```markdown"):].strip()
    elif text.startswith("```"):
        text = text[len("```"):].strip()
    if text.endswith("```"):
        text = text[:-3].strip()
    return text


def generate_study_guide(
    document: ExtractedDocument,
    instructions: str = "",
    generator: str = "claude-code",
    model: str | None = None,
    mode: str = "overview",
) -> StudyGuide:
    """Generate a markdown study guide from an extracted document."""
    user_prompt = build_study_guide_user_prompt(document, instructions)
    system_prompt = get_study_guide_system_prompt(mode)

    response = call_llm(
        prompt=user_prompt,
        system_prompt=system_prompt,
        generator=generator,
        model=model,
    )

    if response.truncated:
        print(
            "Warning: Study guide response was truncated by the model's token limit. "
            "The output may be incomplete."
        )

    content_markdown = _normalize_study_guide_markdown(response.text)
    title = ""
    first_line = content_markdown.splitlines()[0].strip() if content_markdown else ""
    if first_line.startswith("#"):
        title = first_line.lstrip("#").strip()

    return StudyGuide(
        content_markdown=content_markdown,
        source=document.source,
        instructions=instructions,
        mode=mode,
        title=title,
    )
