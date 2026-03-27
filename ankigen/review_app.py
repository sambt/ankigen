"""Streamlit review UI for generated flashcards."""

from __future__ import annotations

import os
import signal
import sys
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

# Add project root to path so we can import ankigen
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ankigen.models import CardSet, CardType
from ankigen import anki_client


def _get_json_path() -> str | None:
    """Find the JSON file path from Streamlit args."""
    for arg in sys.argv[1:]:
        if arg.endswith(".json") and Path(arg).exists():
            return arg
    return None


def _write_done_marker() -> None:
    """Write a .done file next to the JSON so the CLI knows review is complete."""
    json_path = _get_json_path()
    if json_path:
        Path(json_path + ".done").touch()


def load_cards() -> CardSet:
    """Load the card set from the JSON file passed as a Streamlit arg."""
    # Streamlit passes extra args after "--"
    args = sys.argv[1:]
    # Find the JSON file path (skip streamlit's own args)
    json_path = None
    for arg in args:
        if arg.endswith(".json") and Path(arg).exists():
            json_path = arg
            break

    if json_path is None:
        st.error("No card set JSON file provided. Run via `ankigen` CLI.")
        st.stop()

    return CardSet.load(json_path)


def render_math_text(text: str) -> str:
    r"""Prepare text for Streamlit's st.markdown with LaTeX support.

    Streamlit's st.markdown renders LaTeX between $...$ delimiters.
    Anki uses \(...\) and \[...\]. Convert for preview.
    """
    import re
    # \[...\] → $$...$$
    text = re.sub(r'\\\[(.+?)\\\]', r'$$\1$$', text, flags=re.DOTALL)
    # \(...\) → $...$
    text = re.sub(r'\\\((.+?)\\\)', r'$\1$', text)
    return text


def _inject_keyboard_shortcuts():
    """Inject JavaScript for keyboard navigation.

    - Left/Right arrows: navigate between cards
    - Space: toggle approve/reject on current card
    Shortcuts are disabled when the user is typing in an input or textarea.
    """
    components.html("""
    <script>
    const doc = window.parent.document;
    doc.addEventListener('keydown', function(e) {
        // Don't capture when typing in inputs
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
            // Find the approve checkbox (first checkbox on the page)
            const checkbox = doc.querySelector('input[type="checkbox"]');
            if (checkbox) checkbox.click();
        }
    });
    </script>
    """, height=0)


def main():
    st.set_page_config(page_title="AnkiGen Review", layout="wide")
    st.title("AnkiGen — Flashcard Review")

    # Load cards
    if "card_set" not in st.session_state:
        st.session_state.card_set = load_cards()
        st.session_state.approved = [True] * len(st.session_state.card_set.cards)
        st.session_state.card_idx = 1  # 1-indexed, used as slider value
        st.session_state.submitted = False

    card_set: CardSet = st.session_state.card_set
    cards = card_set.cards

    if not cards:
        st.warning("No cards were generated.")
        st.stop()

    if st.session_state.submitted:
        st.success("Cards submitted to Anki! You can close this tab.")
        st.info("The Streamlit server is still running. Click below to stop it, "
                "or press Ctrl+C in the terminal.")
        if st.button("Stop server", type="primary"):
            # Write a done marker so the CLI knows we finished
            _write_done_marker()
            os.kill(os.getpid(), signal.SIGTERM)
        st.stop()

    # Inject keyboard shortcuts
    _inject_keyboard_shortcuts()

    # --- Sidebar ---
    with st.sidebar:
        st.header("Summary")
        total = len(cards)
        approved_count = sum(st.session_state.approved)
        st.metric("Total Cards", total)
        st.metric("Approved", approved_count)
        st.metric("Rejected", total - approved_count)

        st.divider()
        st.subheader("Source")
        st.text(card_set.source or "Unknown")

        st.subheader("Target Deck")
        # Try to get deck list from AnkiConnect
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
            st.warning("AnkiConnect not available. Use Export instead.")

        st.divider()

        # Bulk actions
        st.subheader("Bulk Actions")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("Approve All"):
                st.session_state.approved = [True] * total
                st.rerun()
        with col2:
            if st.button("Reject All"):
                st.session_state.approved = [False] * total
                st.rerun()

        st.divider()

        # Submit / Export
        if anki_available:
            if st.button("Submit to Anki", type="primary"):
                approved_cards = [c for c, a in zip(cards, st.session_state.approved) if a]
                if approved_cards:
                    try:
                        ids = anki_client.add_cards(approved_cards, card_set.deck)
                        added = sum(1 for i in ids if i is not None)
                        st.success(f"Added {added} cards to '{card_set.deck}'")
                        _write_done_marker()
                        st.session_state.submitted = True
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error: {e}")
                else:
                    st.warning("No cards approved.")

        if st.button("Export .apkg"):
            approved_cards = [c for c, a in zip(cards, st.session_state.approved) if a]
            if approved_cards:
                export_set = CardSet(
                    cards=approved_cards,
                    source=card_set.source,
                    deck=card_set.deck,
                )
                output = Path(card_set.source).stem + ".apkg" if card_set.source else "cards.apkg"
                output_path = Path.cwd() / output
                try:
                    anki_client.export_apkg(export_set, output_path)
                    st.success(f"Exported to {output_path}")
                    _write_done_marker()
                    st.session_state.submitted = True
                    st.rerun()
                except Exception as e:
                    st.error(f"Export error: {e}")
            else:
                st.warning("No cards approved.")

        if st.button("Save Edits"):
            json_path = _get_json_path()
            if json_path:
                card_set.save(json_path)
                st.success("Saved!")

        st.divider()
        st.caption("**Shortcuts:** ←/→ navigate cards, Space toggles approve")

    # --- Main area: Card navigation ---

    # Navigation buttons update the shared card_idx state
    nav_col1, nav_col2, nav_col3 = st.columns([1, 3, 1])
    with nav_col1:
        if st.button("← Previous", disabled=(st.session_state.card_idx <= 1)):
            st.session_state.card_idx -= 1
            st.rerun()
    with nav_col3:
        if st.button("Next →", disabled=(st.session_state.card_idx >= len(cards))):
            st.session_state.card_idx += 1
            st.rerun()

    # Slider shares the same session state key, so it stays synced with buttons
    with nav_col2:
        st.slider(
            "Card",
            min_value=1,
            max_value=len(cards),
            key="card_idx",
            label_visibility="collapsed",
        )

    idx = st.session_state.card_idx - 1  # 0-indexed for array access
    card = cards[idx]

    st.markdown(f"**Card {idx + 1} of {len(cards)}**  |  Type: `{card.type.value}`")

    st.divider()

    # Approve/reject toggle
    st.session_state.approved[idx] = st.checkbox(
        "Approve this card",
        value=st.session_state.approved[idx],
        key=f"approve_{idx}",
    )

    # Card display + editing
    if card.type == CardType.CLOZE:
        st.subheader("Cloze Text")
        col_edit, col_preview = st.columns(2)
        with col_edit:
            new_cloze = st.text_area(
                "Edit cloze text",
                value=card.cloze_text,
                height=150,
                key=f"cloze_{idx}",
            )
            if new_cloze != card.cloze_text:
                card.cloze_text = new_cloze
        with col_preview:
            st.markdown("**Preview:**")
            st.markdown(render_math_text(card.cloze_text))
    else:
        col_front, col_back = st.columns(2)
        with col_front:
            st.subheader("Front")
            new_front = st.text_area(
                "Edit front",
                value=card.front,
                height=150,
                key=f"front_{idx}",
            )
            if new_front != card.front:
                card.front = new_front
            st.markdown("**Preview:**")
            st.markdown(render_math_text(card.front))

        with col_back:
            st.subheader("Back")
            new_back = st.text_area(
                "Edit back",
                value=card.back,
                height=150,
                key=f"back_{idx}",
            )
            if new_back != card.back:
                card.back = new_back
            st.markdown("**Preview:**")
            st.markdown(render_math_text(card.back))

    # Tags
    tags_str = st.text_input(
        "Tags (comma-separated)",
        value=", ".join(card.tags),
        key=f"tags_{idx}",
    )
    card.tags = [t.strip() for t in tags_str.split(",") if t.strip()]

    # Card list overview at the bottom
    st.divider()
    st.subheader("All Cards")
    for i, c in enumerate(cards):
        status = "✅" if st.session_state.approved[i] else "❌"
        label = c.front[:80] if c.type == CardType.BASIC else c.cloze_text[:80]
        current_marker = " ← current" if i == idx else ""
        if st.button(f"{status} {i+1}. [{c.type.value}] {label}{current_marker}", key=f"card_btn_{i}"):
            st.session_state.card_idx = i + 1
            st.rerun()


if __name__ == "__main__":
    main()
