"""Step 1 of ingestion: turn a PDF file into clean text, one entry per page.

We keep the page number with each piece of text so we can cite it later.
"""
import re
from dataclasses import dataclass

import pymupdf as fitz  # PyMuPDF ("fitz" is its traditional alias)

from app.exceptions import EmptyDocumentError, InvalidPDFError


@dataclass
class PageText:
    page: int  # 1-based page number (what humans see)
    text: str


def clean_text(text: str) -> str:
    """Normalise whitespace and re-join words hyphenated across line breaks."""
    text = text.replace("\x00", "")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # "infor-\nmation" -> "information"
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pages(pdf_bytes: bytes) -> list[PageText]:
    """Extract text from every page. Raises if the PDF is broken or has no text."""
    if not pdf_bytes.startswith(b"%PDF"):
        raise InvalidPDFError("File is not a valid PDF.")
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:  # PyMuPDF raises various error types for corrupt files
        raise InvalidPDFError(f"Could not open PDF: {exc}") from exc

    with doc:
        if doc.needs_pass:
            raise InvalidPDFError("PDF is password-protected.")
        pages = [
            PageText(page=i + 1, text=clean_text(page.get_text("text")))
            for i, page in enumerate(doc)
        ]

    pages = [p for p in pages if p.text]
    if not pages:
        raise EmptyDocumentError(
            "No extractable text found. The PDF may be scanned images (needs OCR)."
        )
    return pages
