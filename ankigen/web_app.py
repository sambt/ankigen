"""Full-pipeline Streamlit web app for AnkiGen."""

from __future__ import annotations

import re
import sys
import os
import signal
import tempfile
from pathlib import Path
from datetime import datetime

import streamlit as st
import streamlit.components.v1 as components

# Add project root to path so we can import ankigen
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ankigen.models import CardSet, CardType, StudyGuide
from ankigen.extract import extract_document, parse_pages, EXTRACTORS
from ankigen.generate import generate_cards
from ankigen.study_guide import generate_study_guide
from ankigen.study_guide_prompts import STUDY_GUIDE_MODES, STUDY_GUIDE_MODE_DESCRIPTIONS
from ankigen.prompts import MODES, MODE_DESCRIPTIONS
from ankigen.llm import GENERATORS
from ankigen import anki_client

CARDS_DIR = Path.home() / ".ankigen" / "cards"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def render_math_text(text: str) -> str:
    r"""Convert Anki MathJax delimiters to standard $...$ for Streamlit rendering."""
    text = re.sub(r'\\\[(.+?)\\\]', r'$$\1$$', text, flags=re.DOTALL)
    text = re.sub(r'\\\((.+?)\\\)', r'$\1$', text)
    return text


def _default_json_path(source: str) -> Path:
    CARDS_DIR.mkdir(parents=True, exist_ok=True)
    stem = Path(source).stem if source and not source.startswith("http") else "cards"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return CARDS_DIR / f"{stem}_{timestamp}.json"


def _inject_keyboard_shortcuts():
    """Left/Right arrows navigate cards, Space toggles approve."""
    components.html("""
    <script>
    const doc = window.parent.document;
    doc.addEventListener('keydown', function(e) {
        const tag = e.target.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA') return;
        if (e.key === 'ArrowLeft') {
            e.preventDefault();
            const btn = Array.from(doc.querySelectorAll('button'))
                .find(b => b.innerText.includes('Previous'));
            if (btn && !btn.disabled) btn.click();
        } else if (e.key === 'ArrowRight') {
            e.preventDefault();
            const btn = Array.from(doc.querySelectorAll('button'))
                .find(b => b.innerText.includes('Next'));
            if (btn && !btn.disabled) btn.click();
        } else if (e.key === ' ') {
            e.preventDefault();
            const checkbox = doc.querySelector('input[type="checkbox"]');
            if (checkbox) checkbox.click();
        }
    });
    </script>
    """, height=0)


# ---------------------------------------------------------------------------
# Page: Configure
# ---------------------------------------------------------------------------

def _page_configure():
    """Render the configuration sidebar and main area."""

    st.header("Source")

    source_type = st.radio(
        "Source type",
        ["Upload PDF", "File path", "URL"],
        horizontal=True,
    )

    source_path = None
    if source_type == "Upload PDF":
        uploaded = st.file_uploader("Choose a PDF", type=["pdf", "txt", "md"])
        if uploaded is not None:
            # Save to temp file so extraction can read it
            suffix = Path(uploaded.name).suffix
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix, prefix="ankigen_")
            tmp.write(uploaded.read())
            tmp.close()
            source_path = tmp.name
            st.session_state["_source_display_name"] = uploaded.name
    elif source_type == "File path":
        source_path = st.text_input(
            "Path to PDF, .txt, or .md file",
            placeholder="/path/to/textbook.pdf",
        )
        if source_path:
            st.session_state["_source_display_name"] = Path(source_path).name
    else:
        source_path = st.text_input("URL", placeholder="https://example.com/article")
        if source_path:
            st.session_state["_source_display_name"] = source_path

    st.divider()

    # --- Output type ---
    st.header("Output")
    output_type = st.radio(
        "What to generate",
        ["Flashcards", "Study guide", "Both"],
        horizontal=True,
    )

    wants_flashcards = output_type in ("Flashcards", "Both")
    wants_study_guide = output_type in ("Study guide", "Both")

    # --- Settings columns ---
    settings_cols = st.columns(2 if output_type == "Both" else 1)

    flashcard_mode = "comprehensive"
    deck_name = "Default"
    instructions = ""
    no_duplicates = False

    study_guide_mode = "overview"
    study_instructions = ""

    if wants_flashcards:
        with settings_cols[0]:
            st.subheader("Flashcard settings")
            flashcard_mode = st.selectbox(
                "Card generation mode",
                MODES,
                format_func=lambda m: f"{m} — {MODE_DESCRIPTIONS[m]}",
            )
            deck_name = st.text_input("Target Anki deck", value="Default")
            instructions = st.text_area(
                "Custom instructions (optional)",
                placeholder='e.g. "focus on chapter 8" or "emphasize proofs"',
            )
            no_duplicates = st.checkbox(
                "Avoid duplicates (fetch existing tags from deck)",
            )

    if wants_study_guide:
        col_idx = 1 if output_type == "Both" else 0
        with settings_cols[col_idx]:
            st.subheader("Study guide settings")
            study_guide_mode = st.selectbox(
                "Study guide mode",
                STUDY_GUIDE_MODES,
                format_func=lambda m: f"{m} — {STUDY_GUIDE_MODE_DESCRIPTIONS[m]}",
            )
            study_instructions = st.text_area(
                "Custom instructions (optional)",
                placeholder='e.g. "focus on key theorems"',
                key="study_instructions",
            )

    st.divider()

    # --- Model configuration ---
    st.header("Models")
    model_col1, model_col2 = st.columns(2)

    with model_col1:
        st.subheader("Extraction")
        extractor = st.selectbox(
            "PDF extraction backend",
            EXTRACTORS,
            format_func=lambda e: {
                "marker": "marker (local, free)",
                "mistral": "Mistral OCR (API)",
                "gemini": "Gemini Flash via OpenRouter (cheapest)",
            }.get(e, e),
        )

    with model_col2:
        st.subheader("Generation")
        generator = st.selectbox(
            "LLM backend",
            GENERATORS,
            format_func=lambda g: {
                "claude-code": "Claude Code CLI (no extra key)",
                "claude-api": "Claude API (Anthropic)",
                "openrouter": "OpenRouter (any model)",
            }.get(g, g),
        )
        model_override = st.text_input(
            "Model override (optional)",
            placeholder="e.g. google/gemini-2.5-pro-preview",
            help="Leave blank for default. Only used with claude-api or openrouter.",
        )

    # --- Page range ---
    pages_str = ""
    if source_type != "URL":
        pages_str = st.text_input(
            "Page range (optional, 1-indexed)",
            placeholder="e.g. 1-10 or 180-210,220-230",
        )

    st.divider()

    # --- Generate button ---
    ready = bool(source_path)
    if st.button("Generate", type="primary", disabled=not ready, use_container_width=True):
        st.session_state["config"] = {
            "source_path": source_path,
            "output_type": output_type,
            "wants_flashcards": wants_flashcards,
            "wants_study_guide": wants_study_guide,
            "flashcard_mode": flashcard_mode,
            "deck_name": deck_name,
            "instructions": instructions,
            "no_duplicates": no_duplicates,
            "study_guide_mode": study_guide_mode,
            "study_instructions": study_instructions,
            "extractor": extractor,
            "generator": generator,
            "model_override": model_override or None,
            "pages_str": pages_str,
        }
        st.session_state["step"] = "processing"
        st.rerun()

    if not ready:
        st.info("Select a source to get started.")


# ---------------------------------------------------------------------------
# Page: Processing
# ---------------------------------------------------------------------------

def _page_processing():
    """Run extraction + generation with progress indicators."""
    cfg = st.session_state["config"]

    st.header("Generating...")
    progress = st.progress(0, text="Starting...")

    # Step 1: Extract
    progress.progress(10, text="Extracting content...")
    pages = parse_pages(cfg["pages_str"]) if cfg["pages_str"] else None
    try:
        document = extract_document(
            cfg["source_path"],
            pages=pages,
            extractor=cfg["extractor"],
        )
    except Exception as e:
        st.error(f"Extraction failed: {e}")
        if st.button("Back to settings"):
            st.session_state["step"] = "configure"
            st.rerun()
        st.stop()

    st.session_state["document"] = document
    char_count = len(document.markdown)
    progress.progress(40, text=f"Extracted {char_count:,} characters.")

    # Step 2: Generate flashcards
    if cfg["wants_flashcards"]:
        progress.progress(50, text="Generating flashcards...")

        existing_tags = None
        if cfg["no_duplicates"] and anki_client.is_available():
            try:
                existing_tags = anki_client.get_existing_tags(cfg["deck_name"])
            except Exception:
                pass

        try:
            card_set = generate_cards(
                content=document.markdown,
                source=cfg["source_path"],
                instructions=cfg["instructions"],
                deck=cfg["deck_name"],
                existing_tags=existing_tags,
                generator=cfg["generator"],
                model=cfg["model_override"],
                mode=cfg["flashcard_mode"],
            )
        except Exception as e:
            st.error(f"Flashcard generation failed: {e}")
            if st.button("Back to settings"):
                st.session_state["step"] = "configure"
                st.rerun()
            st.stop()

        # Save JSON
        json_path = _default_json_path(cfg["source_path"])
        card_set.save(json_path)

        st.session_state["card_set"] = card_set
        st.session_state["json_path"] = str(json_path)
        st.session_state["approved"] = [True] * len(card_set.cards)
        st.session_state["card_idx"] = 1

        if card_set.truncated:
            st.warning(
                f"The LLM response was truncated. "
                f"Recovered {len(card_set.cards)} complete cards from the partial response."
            )

        progress.progress(75, text=f"Generated {len(card_set.cards)} flashcards.")

    # Step 3: Generate study guide
    if cfg["wants_study_guide"]:
        progress.progress(80, text="Generating study guide...")
        try:
            guide = generate_study_guide(
                document=document,
                instructions=cfg["study_instructions"] or cfg["instructions"],
                generator=cfg["generator"],
                model=cfg["model_override"],
                mode=cfg["study_guide_mode"],
            )
        except Exception as e:
            st.error(f"Study guide generation failed: {e}")
            if st.button("Back to settings"):
                st.session_state["step"] = "configure"
                st.rerun()
            st.stop()

        st.session_state["study_guide"] = guide
        progress.progress(95, text="Study guide ready.")

    progress.progress(100, text="Done!")
    st.session_state["step"] = "results"
    st.rerun()


# ---------------------------------------------------------------------------
# Page: Results — flashcard review + study guide
# ---------------------------------------------------------------------------

def _page_results():
    """Display results: flashcard review and/or study guide."""
    cfg = st.session_state["config"]
    has_cards = "card_set" in st.session_state
    has_guide = "study_guide" in st.session_state

    # Tab layout when we have both
    if has_cards and has_guide:
        tab_cards, tab_guide = st.tabs(["Flashcards", "Study Guide"])
        with tab_cards:
            _render_flashcard_review()
        with tab_guide:
            _render_study_guide()
    elif has_cards:
        _render_flashcard_review()
    elif has_guide:
        _render_study_guide()

    # Bottom: start over or quit
    st.divider()
    col_start, col_quit = st.columns(2)
    with col_start:
        if st.button("Start over"):
            for key in list(st.session_state.keys()):
                del st.session_state[key]
            st.rerun()
    with col_quit:
        if st.button("Quit"):
            os.kill(os.getpid(), signal.SIGTERM)


def _render_flashcard_review():
    """Render the flashcard review interface."""
    card_set: CardSet = st.session_state["card_set"]
    cards = card_set.cards

    if not cards:
        st.warning("No flashcards were generated.")
        return

    if st.session_state.get("submitted"):
        st.success("Cards submitted to Anki!")
        return

    _inject_keyboard_shortcuts()

    # --- Sidebar content for flashcard review ---
    with st.sidebar:
        st.header("Review")
        total = len(cards)
        approved_count = sum(st.session_state["approved"])
        col_a, col_b, col_c = st.columns(3)
        col_a.metric("Total", total)
        col_b.metric("Approved", approved_count)
        col_c.metric("Rejected", total - approved_count)

        st.divider()

        # Deck selection
        st.subheader("Deck")
        anki_available = anki_client.is_available()
        if anki_available:
            try:
                decks = anki_client.get_deck_names()
                if card_set.deck in decks:
                    default_idx = decks.index(card_set.deck)
                else:
                    decks.append(card_set.deck)
                    default_idx = len(decks) - 1
                selected_deck = st.selectbox("Deck", decks, index=default_idx)
                card_set.deck = selected_deck
            except Exception:
                card_set.deck = st.text_input("Deck", value=card_set.deck)
        else:
            card_set.deck = st.text_input("Deck", value=card_set.deck)
            st.caption("AnkiConnect not available. Use Export.")

        st.divider()

        # Bulk actions
        col1, col2 = st.columns(2)
        with col1:
            if st.button("Approve All"):
                st.session_state["approved"] = [True] * total
                st.rerun()
        with col2:
            if st.button("Reject All"):
                st.session_state["approved"] = [False] * total
                st.rerun()

        st.divider()

        # Submit / Export
        if anki_available:
            if st.button("Submit to Anki", type="primary"):
                approved_cards = [c for c, a in zip(cards, st.session_state["approved"]) if a]
                if approved_cards:
                    try:
                        ids = anki_client.add_cards(approved_cards, card_set.deck)
                        added = sum(1 for i in ids if i is not None)
                        st.success(f"Added {added} cards to '{card_set.deck}'")
                        st.session_state["submitted"] = True
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error: {e}")
                else:
                    st.warning("No cards approved.")

        if st.button("Export .apkg"):
            approved_cards = [c for c, a in zip(cards, st.session_state["approved"]) if a]
            if approved_cards:
                export_set = CardSet(cards=approved_cards, source=card_set.source, deck=card_set.deck)
                stem = Path(card_set.source).stem if card_set.source else "cards"
                output_path = Path.cwd() / f"{stem}.apkg"
                try:
                    anki_client.export_apkg(export_set, output_path)
                    st.success(f"Exported to {output_path}")
                except Exception as e:
                    st.error(f"Export error: {e}")
            else:
                st.warning("No cards approved.")

        if st.button("Save edits to JSON"):
            json_path = st.session_state.get("json_path")
            if json_path:
                card_set.save(json_path)
                st.success(f"Saved to {json_path}")

        st.divider()
        st.caption("**Shortcuts:** ←/→ navigate, Space toggles approve")

        st.divider()
        if st.button("Quit", help="Stop the server and return to the terminal"):
            os.kill(os.getpid(), signal.SIGTERM)

    # --- Main area: card navigation + display ---
    nav_col1, nav_col2, nav_col3 = st.columns([1, 3, 1])
    with nav_col1:
        if st.button("← Previous", disabled=(st.session_state["card_idx"] <= 1)):
            st.session_state["card_idx"] -= 1
            st.rerun()
    with nav_col3:
        if st.button("Next →", disabled=(st.session_state["card_idx"] >= len(cards))):
            st.session_state["card_idx"] += 1
            st.rerun()
    with nav_col2:
        st.slider("Card", min_value=1, max_value=len(cards), key="card_idx", label_visibility="collapsed")

    idx = st.session_state["card_idx"] - 1
    card = cards[idx]

    st.markdown(f"**Card {idx + 1} of {len(cards)}**  |  Type: `{card.type.value}`")
    st.divider()

    # Approve toggle
    st.session_state["approved"][idx] = st.checkbox(
        "Approve this card",
        value=st.session_state["approved"][idx],
        key=f"approve_{idx}",
    )

    # Card content
    if card.type == CardType.CLOZE:
        st.subheader("Cloze Text")
        col_edit, col_preview = st.columns(2)
        with col_edit:
            new_cloze = st.text_area("Edit cloze text", value=card.cloze_text, height=150, key=f"cloze_{idx}")
            if new_cloze != card.cloze_text:
                card.cloze_text = new_cloze
        with col_preview:
            st.markdown("**Preview:**")
            st.markdown(render_math_text(card.cloze_text))
    else:
        col_front, col_back = st.columns(2)
        with col_front:
            st.subheader("Front")
            new_front = st.text_area("Edit front", value=card.front, height=150, key=f"front_{idx}")
            if new_front != card.front:
                card.front = new_front
            st.markdown("**Preview:**")
            st.markdown(render_math_text(card.front))
        with col_back:
            st.subheader("Back")
            new_back = st.text_area("Edit back", value=card.back, height=150, key=f"back_{idx}")
            if new_back != card.back:
                card.back = new_back
            st.markdown("**Preview:**")
            st.markdown(render_math_text(card.back))

    # Tags
    tags_str = st.text_input("Tags (comma-separated)", value=", ".join(card.tags), key=f"tags_{idx}")
    card.tags = [t.strip() for t in tags_str.split(",") if t.strip()]

    # Card list
    st.divider()
    with st.expander("All cards", expanded=False):
        for i, c in enumerate(cards):
            status = "✅" if st.session_state["approved"][i] else "❌"
            label = c.front[:80] if c.type == CardType.BASIC else c.cloze_text[:80]
            current_marker = " ←" if i == idx else ""
            if st.button(f"{status} {i+1}. [{c.type.value}] {label}{current_marker}", key=f"card_btn_{i}"):
                st.session_state["card_idx"] = i + 1
                st.rerun()


def _render_study_guide():
    """Render the study guide display."""
    guide: StudyGuide = st.session_state["study_guide"]

    if guide.title:
        st.subheader(guide.title)

    st.markdown(guide.content_markdown)

    st.divider()

    # Download button
    st.download_button(
        "Download as Markdown",
        data=guide.content_markdown,
        file_name=f"{guide.title or 'study-guide'}.md",
        mime="text/markdown",
    )

    # Save to disk
    col1, col2 = st.columns(2)
    with col1:
        save_path = st.text_input(
            "Save path",
            value=f"{Path(guide.source).stem if guide.source else 'study-guide'}.study-guide.md",
            key="guide_save_path",
        )
    with col2:
        st.write("")  # spacing
        st.write("")
        if st.button("Save to disk"):
            try:
                guide.save_markdown(save_path)
                st.success(f"Saved to {save_path}")
            except Exception as e:
                st.error(f"Error: {e}")


# ---------------------------------------------------------------------------
# Main app
# ---------------------------------------------------------------------------

def main():
    st.set_page_config(
        page_title="AnkiGen",
        layout="wide",
        initial_sidebar_state="auto",
    )
    st.title("AnkiGen")

    if "step" not in st.session_state:
        st.session_state["step"] = "configure"

    step = st.session_state["step"]

    if step == "configure":
        _page_configure()
    elif step == "processing":
        _page_processing()
    elif step == "results":
        _page_results()


if __name__ == "__main__":
    main()
