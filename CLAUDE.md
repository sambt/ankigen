# AnkiGen

Tool for generating Anki flashcards from PDFs and web content using LLMs.

## Architecture
- `ankigen/cli.py` — CLI entry point, orchestrates the pipeline
- `ankigen/extract.py` — Content extraction: marker-pdf (local), Mistral OCR (API), Gemini Flash (OpenRouter), trafilatura (URLs)
- `ankigen/generate.py` — LLM card generation: Claude Code CLI, Claude API, or OpenRouter (any model)
- `ankigen/prompts.py` — System prompts encoding flashcard best practices
- `ankigen/models.py` — Pydantic models (Card, CardSet)
- `ankigen/review_app.py` — Streamlit review UI with KaTeX math preview
- `ankigen/anki_client.py` — AnkiConnect API wrapper + genanki fallback

## Key conventions
- Cards use Anki MathJax delimiters: `\(...\)` inline, `\[...\]` display (NOT `$`/`$$`)
- JSON is the intermediate format between pipeline stages
- Extraction is cached in `~/.ankigen/cache/` keyed by source + pages + extractor
- Default LLM engine is Claude Code CLI (`claude -p`), but Claude API and OpenRouter are also supported
