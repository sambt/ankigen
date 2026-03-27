"""Data models for flashcard generation pipeline."""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field


class CardType(str, Enum):
    BASIC = "basic"
    CLOZE = "cloze"


class Card(BaseModel):
    """A single Anki flashcard."""

    type: CardType = CardType.BASIC
    front: str = ""
    back: str = ""
    cloze_text: str = ""  # For cloze cards: "The {{c1::answer}} is here"
    tags: list[str] = Field(default_factory=list)
    source: str = ""  # Source document/URL

    @property
    def display_front(self) -> str:
        if self.type == CardType.CLOZE:
            return self.cloze_text
        return self.front

    @property
    def display_back(self) -> str:
        if self.type == CardType.CLOZE:
            return self.cloze_text
        return self.back


class CardSet(BaseModel):
    """A collection of generated flashcards with metadata."""

    cards: list[Card] = Field(default_factory=list)
    source: str = ""  # Original source path or URL
    instructions: str = ""  # User instructions used during generation
    deck: str = "Default"  # Target Anki deck
    truncated: bool = False  # True if the LLM response was cut off

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.model_dump_json(indent=2))

    @classmethod
    def load(cls, path: str | Path) -> CardSet:
        return cls.model_validate_json(Path(path).read_text())


class ExtractedAsset(BaseModel):
    """A non-text asset extracted from a source document."""

    id: str
    kind: str
    path: str
    page: int | None = None
    caption: str = ""


class ExtractedDocument(BaseModel):
    """Extracted source content plus future asset metadata."""

    source: str
    extractor: str
    markdown: str
    assets: list[ExtractedAsset] = Field(default_factory=list)


class StudyGuide(BaseModel):
    """A generated markdown study guide."""

    content_markdown: str
    source: str = ""
    instructions: str = ""
    mode: str = "overview"
    title: str = ""

    def save_markdown(self, path: str | Path) -> None:
        Path(path).write_text(self.content_markdown)
