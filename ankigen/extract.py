"""Content extraction from PDFs and web URLs, with caching."""

from __future__ import annotations

import base64
import hashlib
import os
import re
from pathlib import Path
from urllib.parse import urlparse

import requests as http_requests

CACHE_DIR = Path.home() / ".ankigen" / "cache"

EXTRACTORS = ("marker", "mistral", "gemini")


def is_url(source: str) -> bool:
    """Check if a source string is a URL."""
    parsed = urlparse(source)
    return parsed.scheme in ("http", "https")


def parse_pages(pages_str: str) -> list[int]:
    """Parse a 1-indexed page range string into a list of 0-indexed page numbers.

    Examples:
        "5"       → [4]
        "1-10"    → [0, 1, ..., 9]
        "1-5,20"  → [0, 1, 2, 3, 4, 19]
    """
    result = []
    for part in pages_str.split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-", 1)
            result.extend(range(int(start) - 1, int(end)))
        else:
            result.append(int(part) - 1)
    return sorted(set(result))


# ---------------------------------------------------------------------------
# PDF page rendering (shared by gemini backend)
# ---------------------------------------------------------------------------

def _render_pdf_pages_to_images(path: str, pages: list[int] | None = None) -> list[str]:
    """Render PDF pages to base64-encoded PNG images.

    Returns a list of base64 strings, one per page.
    """
    import fitz  # PyMuPDF (bundled with marker-pdf)

    doc = fitz.open(path)
    page_indices = pages if pages is not None else list(range(len(doc)))
    images = []
    for idx in page_indices:
        page = doc.load_page(idx)
        pix = page.get_pixmap(dpi=200)
        images.append(base64.b64encode(pix.tobytes("png")).decode())
    doc.close()
    return images


# ---------------------------------------------------------------------------
# Extractor: marker-pdf (local)
# ---------------------------------------------------------------------------

def extract_pdf_marker(path: str, pages: list[int] | None = None) -> str:
    """Extract text from a PDF using marker-pdf, preserving LaTeX math."""
    from marker.converters.pdf import PdfConverter
    from marker.models import create_model_dict

    config = {}
    if pages is not None:
        config["page_range"] = pages

    converter = PdfConverter(artifact_dict=create_model_dict(), config=config)
    rendered = converter(path)
    return rendered.markdown


# ---------------------------------------------------------------------------
# Extractor: Mistral OCR (API)
# ---------------------------------------------------------------------------

def extract_pdf_mistral(path: str, pages: list[int] | None = None) -> str:
    """Extract text from a PDF using Mistral OCR API.

    Requires MISTRAL_API_KEY environment variable.
    If pages are specified, only those pages are sent (rendered as images).
    """
    api_key = os.environ.get("MISTRAL_API_KEY")
    if not api_key:
        raise RuntimeError("MISTRAL_API_KEY environment variable is not set.")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    if pages is not None:
        # Mistral OCR doesn't support page ranges natively, so we render
        # the selected pages as images and send them individually.
        images_b64 = _render_pdf_pages_to_images(path, pages)
        all_markdown = []
        for img_b64 in images_b64:
            resp = http_requests.post(
                "https://api.mistral.ai/v1/ocr",
                headers=headers,
                json={
                    "model": "mistral-ocr-latest",
                    "document": {
                        "type": "image_url",
                        "image_url": f"data:image/png;base64,{img_b64}",
                    },
                },
                timeout=120,
            )
            resp.raise_for_status()
            data = resp.json()
            for page in data.get("pages", []):
                all_markdown.append(page.get("markdown", ""))
        return "\n\n".join(all_markdown)
    else:
        # Send the whole PDF as base64
        pdf_b64 = base64.b64encode(Path(path).read_bytes()).decode()
        resp = http_requests.post(
            "https://api.mistral.ai/v1/ocr",
            headers=headers,
            json={
                "model": "mistral-ocr-latest",
                "document": {
                    "type": "document_url",
                    "document_url": f"data:application/pdf;base64,{pdf_b64}",
                },
            },
            timeout=300,
        )
        resp.raise_for_status()
        data = resp.json()
        parts = [page.get("markdown", "") for page in data.get("pages", [])]
        return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Extractor: Gemini Flash via OpenRouter (API)
# ---------------------------------------------------------------------------

_GEMINI_EXTRACTION_PROMPT = r"""Extract ALL text content from this PDF page into Markdown format.

Rules:
- Preserve all mathematical expressions as LaTeX using $...$ for inline and $$...$$ for display math.
- Preserve headings, bullet points, tables, and document structure.
- Do NOT summarize or omit any content. Extract everything verbatim.
- Do NOT add commentary or explanations. Output ONLY the extracted markdown.
"""


def extract_pdf_gemini(path: str, pages: list[int] | None = None) -> str:
    """Extract text from a PDF using Gemini Flash via OpenRouter.

    Requires OPENROUTER_KEY environment variable.
    Sends each page as an image to the vision model.
    """
    api_key = os.environ.get("OPENROUTER_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_KEY environment variable is not set.")

    images_b64 = _render_pdf_pages_to_images(path, pages)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    all_markdown = []
    for img_b64 in images_b64:
        resp = http_requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers=headers,
            json={
                "model": "google/gemini-2.5-flash-preview",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": _GEMINI_EXTRACTION_PROMPT},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/png;base64,{img_b64}",
                                },
                            },
                        ],
                    }
                ],
                "max_tokens": 8192,
            },
            timeout=120,
        )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        all_markdown.append(content)

    return "\n\n".join(all_markdown)


# ---------------------------------------------------------------------------
# Web extraction
# ---------------------------------------------------------------------------

def extract_url(url: str) -> str:
    """Extract main content from a web URL using trafilatura."""
    import trafilatura

    downloaded = trafilatura.fetch_url(url)
    if downloaded is None:
        raise ValueError(f"Failed to fetch URL: {url}")

    text = trafilatura.extract(
        downloaded,
        include_formatting=True,
        include_links=False,
        include_images=False,
    )
    if text is None:
        raise ValueError(f"Failed to extract content from: {url}")

    return text


# ---------------------------------------------------------------------------
# Cache helpers
# ---------------------------------------------------------------------------

def _cache_key(
    source: str,
    pages: list[int] | None = None,
    extractor: str = "marker",
) -> str:
    """Generate a cache key for a source.

    Includes extractor name so different backends get separate caches.
    """
    if is_url(source):
        return hashlib.sha256(f"{source}:{extractor}".encode()).hexdigest()
    path = Path(source).resolve()
    mtime = str(path.stat().st_mtime)
    pages_str = str(sorted(pages)) if pages else "all"
    return hashlib.sha256(
        f"{path}:{mtime}:{pages_str}:{extractor}".encode()
    ).hexdigest()


def _get_cached(
    source: str,
    pages: list[int] | None = None,
    extractor: str = "marker",
) -> str | None:
    """Return cached extraction if available."""
    cache_file = CACHE_DIR / f"{_cache_key(source, pages, extractor)}.md"
    if cache_file.exists():
        return cache_file.read_text()
    return None


def _save_cache(
    source: str,
    content: str,
    pages: list[int] | None = None,
    extractor: str = "marker",
) -> Path:
    """Save extracted content to cache."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{_cache_key(source, pages, extractor)}.md"
    cache_file.write_text(content)
    return cache_file


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

_PDF_EXTRACTORS = {
    "marker": extract_pdf_marker,
    "mistral": extract_pdf_mistral,
    "gemini": extract_pdf_gemini,
}


def extract(
    source: str,
    no_cache: bool = False,
    pages: list[int] | None = None,
    extractor: str = "marker",
) -> str:
    """Auto-detect source type and extract content, with caching.

    Extracted content is cached in ~/.ankigen/cache/ so repeated runs
    against the same source (e.g., different chapters) skip extraction.

    Args:
        source: A file path to a PDF or a URL.
        no_cache: If True, bypass the cache and re-extract.
        pages: Optional list of 0-indexed page numbers (for PDFs only).
        extractor: PDF extraction backend — "marker" (local), "mistral", or "gemini".

    Returns:
        Extracted text content with math notation preserved.
    """
    if not no_cache:
        cached = _get_cached(source, pages, extractor)
        if cached is not None:
            return cached

    if is_url(source):
        content = extract_url(source)
    else:
        path = Path(source)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {source}")

        suffix = path.suffix.lower()
        if suffix == ".pdf":
            extract_fn = _PDF_EXTRACTORS.get(extractor)
            if extract_fn is None:
                raise ValueError(
                    f"Unknown extractor: {extractor}. Choose from: {', '.join(EXTRACTORS)}"
                )
            content = extract_fn(source, pages=pages)
        elif suffix in (".txt", ".md"):
            content = path.read_text()
        else:
            raise ValueError(f"Unsupported file type: {suffix}. Use .pdf, .txt, or .md")

    _save_cache(source, content, pages, extractor)
    return content
