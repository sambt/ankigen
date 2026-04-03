"""CLI entry point for AnkiGen."""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .extract import extract_document, parse_pages, EXTRACTORS
from .generate import generate_cards, GENERATORS
from .prompts import MODES, MODE_DESCRIPTIONS
from .study_guide import generate_study_guide
from .study_guide_prompts import STUDY_GUIDE_MODES, STUDY_GUIDE_MODE_DESCRIPTIONS
from .anki_client import is_available, get_existing_tags, add_cards, export_apkg
from .models import CardSet

CARDS_DIR = Path.home() / ".ankigen" / "cards"


def _launch_gui():
    """Launch the Streamlit web GUI."""
    print("Launching AnkiGen web interface...")
    subprocess.run(
        [sys.executable, "-m", "streamlit", "run",
         str(Path(__file__).parent / "web_app.py")],
    )


def _default_json_path(source: str) -> Path:
    """Generate a default JSON output path in ~/.ankigen/cards/."""
    CARDS_DIR.mkdir(parents=True, exist_ok=True)
    if source.startswith(("http://", "https://")):
        parsed = urlparse(source)
        stem = Path(parsed.path).stem or parsed.netloc or "cards"
    else:
        stem = Path(source).stem or "cards"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return CARDS_DIR / f"{stem}_{timestamp}.json"


def main():
    parser = argparse.ArgumentParser(
        prog="ankigen",
        description="Generate Anki flashcards from PDFs and web content using Claude.",
    )
    parser.add_argument(
        "source",
        nargs="?",
        default=None,
        help="Path to a PDF file, or a URL to a web page. If omitted, launches the web GUI.",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Launch the web-based GUI instead of running the CLI pipeline.",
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
        help="Save generated cards to a specific JSON file (default: ~/.ankigen/cards/).",
    )
    parser.add_argument(
        "--output-type",
        choices=("flashcards", "study-guide", "both"),
        default="flashcards",
        help="What to generate. Default: flashcards.",
    )
    study_mode_help_lines = [f"{m}: {d}" for m, d in STUDY_GUIDE_MODE_DESCRIPTIONS.items()]
    parser.add_argument(
        "--study-guide-mode",
        choices=STUDY_GUIDE_MODES,
        default="overview",
        help="Study guide mode. " + " | ".join(study_mode_help_lines),
    )
    parser.add_argument(
        "--output-markdown",
        metavar="PATH",
        help="Save generated study guide markdown to a specific path.",
    )

    args = parser.parse_args()

    # Launch web GUI if no source provided or --gui flag
    if args.gui or args.source is None:
        _launch_gui()
        return

    def default_markdown_path(source: str) -> Path:
        if source.startswith(("http://", "https://")):
            parsed = urlparse(source)
            stem = Path(parsed.path).stem or parsed.netloc or "study-guide"
        else:
            stem = Path(source).stem or "study-guide"
        return Path(f"{stem}.study-guide.md")

    wants_flashcards = args.output_type in ("flashcards", "both")
    wants_study_guide = args.output_type in ("study-guide", "both")

    # Step 1: Extract content (uses cache by default)
    pages = parse_pages(args.pages) if args.pages else None
    page_msg = f" (pages {args.pages})" if args.pages else ""
    print(f"Extracting content from: {args.source}{page_msg} [extractor: {args.extractor}]")
    try:
        document = extract_document(
            args.source,
            no_cache=args.no_cache,
            pages=pages,
            extractor=args.extractor,
        )
    except Exception as e:
        print(f"Error extracting content: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Extracted {len(document.markdown)} characters of text.")

    if wants_study_guide:
        model_msg = f" ({args.model})" if args.model else ""
        print(
            "Generating study guide "
            f"[generator: {args.generator}{model_msg}, mode: {args.study_guide_mode}]..."
        )
        try:
            guide = generate_study_guide(
                document=document,
                instructions=args.instructions,
                generator=args.generator,
                model=args.model,
                mode=args.study_guide_mode,
            )
        except Exception as e:
            print(f"Error generating study guide: {e}", file=sys.stderr)
            sys.exit(1)

        markdown_path = Path(args.output_markdown) if args.output_markdown else default_markdown_path(args.source)
        guide.save_markdown(markdown_path)
        print(f"Study guide saved to: {markdown_path}")

    if wants_flashcards:
        # Step 2: Optionally fetch existing tags for duplicate avoidance
        existing_tags = None
        if args.no_duplicates and is_available():
            print(f"Fetching existing tags from deck '{args.deck}' for duplicate avoidance...")
            try:
                existing_tags = get_existing_tags(args.deck)
                print(f"Found {len(existing_tags)} existing topic tags: {', '.join(existing_tags[:20])}")
            except Exception as e:
                print(f"Warning: could not fetch existing tags: {e}")

        # Step 3: Generate cards via LLM (with truncation handling)
        card_set = _generate_with_truncation_handling(
            content=document.markdown,
            source=args.source,
            instructions=args.instructions,
            deck=args.deck,
            existing_tags=existing_tags,
            generator=args.generator,
            model=args.model,
            mode=args.mode,
        )

        print(f"Generated {len(card_set.cards)} cards.")

        # Step 4: Save cards to JSON
        if args.output_json:
            json_path = Path(args.output_json)
        else:
            json_path = _default_json_path(args.source)
        card_set.save(json_path)
        print(f"Cards saved to: {json_path}")

        # Step 5: Export or review
        if args.export:
            output_path = export_apkg(card_set, args.export)
            print(f"Exported {len(card_set.cards)} cards to: {output_path}")
        elif args.no_review:
            if not is_available():
                print("Error: AnkiConnect is not available. Start Anki or use --export.", file=sys.stderr)
                sys.exit(1)
            ids = add_cards(card_set.cards, args.deck)
            added = sum(1 for i in ids if i is not None)
            print(f"Added {added} cards to deck '{args.deck}'.")
        else:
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


def _generate_with_truncation_handling(
    content: str,
    source: str,
    instructions: str,
    deck: str,
    existing_tags: list[str] | None,
    generator: str,
    model: str | None,
    mode: str,
) -> CardSet:
    """Generate cards, handling truncation with user-interactive retry/recover."""
    model_msg = f" ({model})" if model else ""
    print(f"Generating flashcards [generator: {generator}{model_msg}, mode: {mode}]...")

    while True:
        try:
            card_set = generate_cards(
                content=content,
                source=source,
                instructions=instructions,
                deck=deck,
                existing_tags=existing_tags,
                generator=generator,
                model=model,
                mode=mode,
            )
        except Exception as e:
            print(f"Error generating cards: {e}", file=sys.stderr)
            sys.exit(1)

        if not card_set.truncated:
            return card_set

        # Truncation detected — warn and offer choices
        print(
            f"\nWarning: The LLM response was truncated (hit token limit). "
            f"Recovered {len(card_set.cards)} complete cards from the partial response."
        )
        print("Some cards were likely lost.")
        print()
        print("Options:")
        print("  [r] Retry with a fresh API call")
        print("  [c] Continue with the recovered cards")

        try:
            choice = input("Choose [r/c] (default: c): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            choice = "c"

        if choice == "r":
            print(f"\nRetrying generation [generator: {generator}{model_msg}, mode: {mode}]...")
            continue
        else:
            print(f"Continuing with {len(card_set.cards)} recovered cards.")
            return card_set


if __name__ == "__main__":
    main()
