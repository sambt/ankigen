"""CLI entry point for AnkiGen."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from .extract import extract, parse_pages, EXTRACTORS
from .generate import generate_cards, GENERATORS
from .prompts import MODES, MODE_DESCRIPTIONS
from .anki_client import is_available, get_existing_tags, add_cards, export_apkg
from .models import CardSet


def main():
    parser = argparse.ArgumentParser(
        prog="ankigen",
        description="Generate Anki flashcards from PDFs and web content using Claude.",
    )
    parser.add_argument(
        "source",
        help="Path to a PDF file, or a URL to a web page.",
    )
    parser.add_argument(
        "--instructions", "-i",
        default="",
        help='Custom instructions for card generation (e.g., "focus on chapter 8").',
    )
    parser.add_argument(
        "--deck", "-d",
        default="Default",
        help="Target Anki deck name (e.g., 'ML::Transformers'). Default: 'Default'.",
    )
    parser.add_argument(
        "--no-review",
        action="store_true",
        help="Skip the review UI and add all generated cards directly.",
    )
    parser.add_argument(
        "--export", "-e",
        metavar="PATH",
        help="Export cards to an .apkg file instead of using AnkiConnect.",
    )
    parser.add_argument(
        "--no-duplicates",
        action="store_true",
        help="Fetch existing cards from the deck and instruct Claude to avoid duplicates.",
    )
    parser.add_argument(
        "--extractor", "-x",
        choices=EXTRACTORS,
        default="marker",
        help="PDF extraction backend (default: marker). Options: marker (local), mistral (API), gemini (OpenRouter).",
    )
    parser.add_argument(
        "--pages", "-p",
        metavar="RANGE",
        help='Page range to extract (1-indexed). Examples: "1-10", "5", "1-5,20-30".',
    )
    parser.add_argument(
        "--generator", "-g",
        choices=GENERATORS,
        default="claude-code",
        help="LLM backend for card generation (default: claude-code). "
             "Options: claude-code (CLI), claude-api (Anthropic API), openrouter.",
    )
    parser.add_argument(
        "--model", "-m",
        default=None,
        help="Model override for claude-api or openrouter backends "
             "(e.g., 'claude-sonnet-4-20250514', 'google/gemini-2.5-pro-preview').",
    )

    mode_help_lines = [f"{m}: {d}" for m, d in MODE_DESCRIPTIONS.items()]
    parser.add_argument(
        "--mode",
        choices=MODES,
        default="comprehensive",
        help="Card generation mode. " + " | ".join(mode_help_lines),
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Force re-extraction even if a cached version exists.",
    )
    parser.add_argument(
        "--output-json", "-o",
        metavar="PATH",
        help="Save generated cards to a specific JSON file (default: auto-generated temp file).",
    )

    args = parser.parse_args()

    # Step 1: Extract content (uses cache by default)
    pages = parse_pages(args.pages) if args.pages else None
    page_msg = f" (pages {args.pages})" if args.pages else ""
    print(f"Extracting content from: {args.source}{page_msg} [extractor: {args.extractor}]")
    try:
        content = extract(args.source, no_cache=args.no_cache, pages=pages, extractor=args.extractor)
    except Exception as e:
        print(f"Error extracting content: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Extracted {len(content)} characters of text.")

    # Step 2: Optionally fetch existing tags for duplicate avoidance
    existing_tags = None
    if args.no_duplicates and is_available():
        print(f"Fetching existing tags from deck '{args.deck}' for duplicate avoidance...")
        try:
            existing_tags = get_existing_tags(args.deck)
            print(f"Found {len(existing_tags)} existing topic tags: {', '.join(existing_tags[:20])}")
        except Exception as e:
            print(f"Warning: could not fetch existing tags: {e}")

    # Step 3: Generate cards via LLM
    model_msg = f" ({args.model})" if args.model else ""
    print(f"Generating flashcards [generator: {args.generator}{model_msg}, mode: {args.mode}]...")
    try:
        card_set = generate_cards(
            content=content,
            source=args.source,
            instructions=args.instructions,
            deck=args.deck,
            existing_tags=existing_tags,
            generator=args.generator,
            model=args.model,
            mode=args.mode,
        )
    except Exception as e:
        print(f"Error generating cards: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Generated {len(card_set.cards)} cards.")

    # Step 4: Save cards to JSON
    if args.output_json:
        json_path = Path(args.output_json)
    else:
        json_path = Path(tempfile.mktemp(suffix=".json", prefix="ankigen_"))
    card_set.save(json_path)
    print(f"Cards saved to: {json_path}")

    # Step 5: Export or review
    if args.export:
        # Direct export to .apkg
        output_path = export_apkg(card_set, args.export)
        print(f"Exported {len(card_set.cards)} cards to: {output_path}")
    elif args.no_review:
        # Direct add to Anki without review
        if not is_available():
            print("Error: AnkiConnect is not available. Start Anki or use --export.", file=sys.stderr)
            sys.exit(1)
        ids = add_cards(card_set.cards, args.deck)
        added = sum(1 for i in ids if i is not None)
        print(f"Added {added} cards to deck '{args.deck}'.")
    else:
        # Launch Streamlit review UI
        print("Launching review UI...")
        print("When you're done reviewing, click 'Submit to Anki' or 'Export .apkg',")
        print("then click 'Stop server' to return here.")
        subprocess.run(
            [sys.executable, "-m", "streamlit", "run",
             str(Path(__file__).parent / "review_app.py"),
             "--", str(json_path)],
        )
        done_marker = Path(str(json_path) + ".done")
        if done_marker.exists():
            done_marker.unlink()
            print("Review complete.")
        else:
            print("Review UI closed.")


if __name__ == "__main__":
    main()
