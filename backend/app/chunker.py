"""Step 2 of ingestion: split page text into overlapping chunks.

Why chunk? Embedding models work best on short passages, and the LLM's prompt
has limited room. Overlap keeps sentences that straddle a boundary findable.

Strategy ("recursive" splitting): try to break on paragraph boundaries first,
then sentences, then words, so chunks stay semantically coherent.
Chunks never cross pages, so every chunk has exactly one page citation.
"""
import re
from dataclasses import dataclass

from app.pdf_loader import PageText

_SEPARATORS = ["\n\n", "\n", r"(?<=[.!?])\s+", " "]


@dataclass
class Chunk:
    text: str
    page: int
    chunk_index: int


def _split(text: str, size: int, separators: list[str]) -> list[str]:
    """Recursively split text into pieces no longer than `size` characters."""
    if len(text) <= size:
        return [text]
    if not separators:  # no separator left: hard cut
        return [text[i : i + size] for i in range(0, len(text), size)]

    sep, rest = separators[0], separators[1:]
    parts = [p for p in re.split(sep, text) if p.strip()]
    if len(parts) == 1:
        return _split(text, size, rest)

    pieces: list[str] = []
    for part in parts:
        pieces.extend(_split(part, size, rest) if len(part) > size else [part])
    return pieces


def _merge(pieces: list[str], size: int, overlap: int) -> list[str]:
    """Greedily pack small pieces into chunks of ~size chars, with overlap."""
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        piece = piece.strip()
        candidate = f"{current} {piece}".strip()
        if len(candidate) <= size:
            current = candidate
            continue
        if current:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            # start the tail at a word boundary so we don't begin mid-word
            if " " in tail:
                tail = tail[tail.index(" ") + 1 :]
            current = f"{tail} {piece}".strip() if len(tail) + len(piece) < size else piece
        else:
            current = piece
    if current:
        chunks.append(current)
    return chunks


def chunk_pages(pages: list[PageText], chunk_size: int = 800, overlap: int = 150) -> list[Chunk]:
    if overlap >= chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")
    chunks: list[Chunk] = []
    for page in pages:
        pieces = _split(page.text, chunk_size, _SEPARATORS)
        for text in _merge(pieces, chunk_size, overlap):
            chunks.append(Chunk(text=text, page=page.page, chunk_index=len(chunks)))
    return chunks
