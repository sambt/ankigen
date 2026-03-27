"""Prompt construction for markdown study guide generation."""

from __future__ import annotations

from .models import ExtractedDocument

STUDY_GUIDE_MODES = ("overview", "cheatsheet", "core-concepts", "exam-summary")

STUDY_GUIDE_MODE_DESCRIPTIONS = {
    "overview": "Structured summary of the full source",
    "cheatsheet": "Dense, compact reference sheet",
    "core-concepts": "Concept-first guide emphasizing key ideas and relationships",
    "exam-summary": "Definitions, formulas, assumptions, and pitfalls most likely to matter on an exam",
}

_STUDY_GUIDE_PREAMBLE = """You are an expert study-guide writer for technical material in mathematics, statistics, machine learning, and related quantitative subjects.

Produce a concise, high-signal markdown study guide based only on the provided source material.
"""

_SHARED_RULES = r"""## Rules

- Output markdown only.
- Be compact and information-dense.
- Organize the guide with clear headings.
- Use bullet points where they improve scanability.
- Include formulas when they are important.
- Do not add unsupported claims or outside knowledge.
- Avoid repetition and filler.
- Do not wrap the full answer in code fences.

## Math Formatting

Use standard markdown math delimiters (NOT Anki/MathJax style):
- Inline math: $expression$ (e.g., $\bar{x} \to \mu$)
- Display math: $$expression$$ (e.g., $$P(A|B) = \frac{P(B|A)P(A)}{P(B)}$$)

Do NOT use \(...\) or \[...\] delimiters.
"""

_MODE_OVERVIEW = """## Mode

Write a balanced overview of the source:
- include the main ideas
- explain how the major concepts connect
- include the most important formulas or definitions
- end with a short key takeaways section
"""

_MODE_CHEATSHEET = """## Mode

Write a compact cheat sheet:
- optimize for quick review
- use short bullets over paragraphs
- include key formulas, assumptions, and distinctions
- skip long explanations unless necessary for clarity
"""

_MODE_CORE_CONCEPTS = """## Mode

Write a core concept guide:
- focus on the few ideas that organize the rest of the material
- emphasize relationships, contrasts, and dependencies between concepts
- include only the highest-value formulas and definitions
"""

_MODE_EXAM_SUMMARY = """## Mode

Write an exam-oriented summary:
- prioritize formal definitions, core formulas, assumptions, and common pitfalls
- include short notes on when methods apply or fail
- make the guide easy to review under time pressure
"""

_MODE_PROMPTS = {
    "overview": _MODE_OVERVIEW,
    "cheatsheet": _MODE_CHEATSHEET,
    "core-concepts": _MODE_CORE_CONCEPTS,
    "exam-summary": _MODE_EXAM_SUMMARY,
}


def get_study_guide_system_prompt(mode: str = "overview") -> str:
    """Return the system prompt for the selected study-guide mode."""
    mode_prompt = _MODE_PROMPTS.get(mode)
    if mode_prompt is None:
        raise ValueError(
            f"Unknown study guide mode: {mode}. "
            f"Choose from: {', '.join(STUDY_GUIDE_MODES)}"
        )

    return "\n\n".join([
        _STUDY_GUIDE_PREAMBLE,
        _SHARED_RULES,
        mode_prompt,
    ])


def build_study_guide_user_prompt(
    document: ExtractedDocument,
    instructions: str = "",
) -> str:
    """Build the user prompt for study-guide generation."""
    parts = [
        "## Source\n\n",
        document.source or "Unknown source",
        "\n\n## Extracted Markdown\n\n",
        document.markdown,
    ]

    if instructions:
        parts.extend([
            "\n\n## Special Instructions\n\n",
            instructions,
        ])

    parts.append(
        "\n\n---\n\nGenerate the markdown study guide now."
    )
    return "".join(parts)
