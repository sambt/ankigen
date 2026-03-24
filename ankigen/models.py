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

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.model_dump_json(indent=2))

    @classmethod
    def load(cls, path: str | Path) -> CardSet:
        return cls.model_validate_json(Path(path).read_text())
