"""AnkiConnect API client and genanki fallback for Anki integration."""

from __future__ import annotations

import random
from pathlib import Path

import requests

from .models import Card, CardSet, CardType

ANKI_CONNECT_URL = "http://localhost:8765"
ANKI_CONNECT_VERSION = 6


# ---------------------------------------------------------------------------
# AnkiConnect helpers
# ---------------------------------------------------------------------------

def _invoke(action: str, **params) -> dict:
    """Send a request to AnkiConnect and return the result."""
    payload = {"action": action, "version": ANKI_CONNECT_VERSION, "params": params}
    resp = requests.post(ANKI_CONNECT_URL, json=payload, timeout=10)
    resp.raise_for_status()
    body = resp.json()
    if body.get("error"):
        raise RuntimeError(f"AnkiConnect error: {body['error']}")
    return body.get("result")


def is_available() -> bool:
    """Check if AnkiConnect is reachable."""
    try:
        _invoke("version")
        return True
    except Exception:
        return False


def get_deck_names() -> list[str]:
    """Return all deck names from Anki."""
    return _invoke("deckNames")


def ensure_deck(deck: str) -> None:
    """Create a deck if it doesn't already exist."""
    _invoke("createDeck", deck=deck)


def get_existing_fronts(deck: str) -> list[str]:
    """Fetch the front text of all notes in a deck (for duplicate avoidance)."""
    note_ids = _invoke("findNotes", query=f'"deck:{deck}"')
    if not note_ids:
        return []
    notes_info = _invoke("notesInfo", notes=note_ids)
    fronts = []
    for note in notes_info:
        fields = note.get("fields", {})
        # Basic cards have "Front", cloze have "Text"
        front = fields.get("Front", {}).get("value", "")
        if not front:
            front = fields.get("Text", {}).get("value", "")
        if front:
            fronts.append(front)
    return fronts


def get_existing_tags(deck: str) -> list[str]:
    """Fetch all unique tags used by notes in a deck.

    Much more compact than fetching all card fronts — scales to thousands of cards.
    """
    note_ids = _invoke("findNotes", query=f'"deck:{deck}"')
    if not note_ids:
        return []
    notes_info = _invoke("notesInfo", notes=note_ids)
    tags: set[str] = set()
    for note in notes_info:
        tags.update(note.get("tags", []))
    return sorted(tags)


def _card_to_note(card: Card, deck: str) -> dict:
    """Convert a Card to an AnkiConnect note object."""
    if card.type == CardType.CLOZE:
        return {
            "deckName": deck,
            "modelName": "Cloze",
            "fields": {
                "Text": card.cloze_text,
                "Extra": "",
            },
            "options": {
                "allowDuplicate": False,
                "duplicateScope": "deck",
            },
            "tags": card.tags,
        }
    else:
        return {
            "deckName": deck,
            "modelName": "Basic",
            "fields": {
                "Front": card.front,
                "Back": card.back,
            },
            "options": {
                "allowDuplicate": False,
                "duplicateScope": "deck",
            },
            "tags": card.tags,
        }


def check_duplicates(cards: list[Card], deck: str) -> list[bool]:
    """Check which cards can be added (True = can add, False = duplicate).

    Returns a list of booleans, one per card.
    """
    notes = [_card_to_note(c, deck) for c in cards]
    results = _invoke("canAddNotesWithErrorDetail", notes=notes)
    return [r["canAdd"] for r in results]


def add_cards(cards: list[Card], deck: str) -> list[int | None]:
    """Add cards to Anki via AnkiConnect. Returns list of note IDs (None for failures)."""
    ensure_deck(deck)
    notes = [_card_to_note(c, deck) for c in cards]
    return _invoke("addNotes", notes=notes)


# ---------------------------------------------------------------------------
# genanki fallback for .apkg export
# ---------------------------------------------------------------------------

def export_apkg(card_set: CardSet, output_path: str | Path) -> Path:
    """Export cards as an .apkg file using genanki."""
    import genanki

    # Stable IDs derived from deck name
    deck_id = abs(hash(card_set.deck)) % (1 << 31)
    basic_model_id = abs(hash("ankigen-basic")) % (1 << 31)
    cloze_model_id = abs(hash("ankigen-cloze")) % (1 << 31)

    basic_model = genanki.Model(
        basic_model_id,
        "AnkiGen Basic",
        fields=[{"name": "Front"}, {"name": "Back"}],
        templates=[
            {
                "name": "Card 1",
                "qfmt": "{{Front}}",
                "afmt": '{{FrontSide}}<hr id="answer">{{Back}}',
            }
        ],
        css=".card { font-family: arial; font-size: 20px; text-align: center; }",
    )

    cloze_model = genanki.Model(
        cloze_model_id,
        "AnkiGen Cloze",
        model_type=genanki.Model.CLOZE,
        fields=[{"name": "Text"}, {"name": "Extra"}],
        templates=[
            {
                "name": "Cloze",
                "qfmt": "{{cloze:Text}}",
                "afmt": "{{cloze:Text}}<br>{{Extra}}",
            }
        ],
        css=".card { font-family: arial; font-size: 20px; text-align: center; }",
    )

    deck = genanki.Deck(deck_id, card_set.deck)

    for card in card_set.cards:
        if card.type == CardType.CLOZE:
            note = genanki.Note(
                model=cloze_model,
                fields=[card.cloze_text, ""],
                tags=card.tags,
                guid=genanki.guid_for(card.cloze_text),
            )
        else:
            note = genanki.Note(
                model=basic_model,
                fields=[card.front, card.back],
                tags=card.tags,
                guid=genanki.guid_for(card.front, card.back),
            )
        deck.add_note(note)

    output_path = Path(output_path)
    genanki.Package(deck).write_to_file(str(output_path))
    return output_path
