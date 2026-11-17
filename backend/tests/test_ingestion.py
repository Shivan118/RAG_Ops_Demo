"""PDF extraction and chunking."""
import pytest

from app.chunker import chunk_pages
from app.exceptions import EmptyDocumentError, InvalidPDFError
from app.pdf_loader import PageText, clean_text, extract_pages
from tests.conftest import make_pdf


def test_extract_pages_keeps_page_numbers(sample_pdf):
    pages = extract_pages(sample_pdf)
    assert [p.page for p in pages] == [1, 2]
    assert "Photosynthesis" in pages[0].text
    assert "mitochondria" in pages[1].text


def test_extract_rejects_non_pdf():
    with pytest.raises(InvalidPDFError):
        extract_pages(b"hello, I am not a pdf")


def test_extract_rejects_corrupt_pdf():
    with pytest.raises(InvalidPDFError):
        extract_pages(b"%PDF-1.7 garbage garbage")


def test_extract_rejects_pdf_without_text():
    with pytest.raises(EmptyDocumentError):
        extract_pages(make_pdf([""]))


def test_clean_text_fixes_hyphenation_and_spaces():
    assert clean_text("infor-\nmation   is    key") == "information is key"


def test_chunks_respect_size_and_page():
    long_text = " ".join(f"Sentence number {i} is here." for i in range(200))
    chunks = chunk_pages([PageText(1, long_text), PageText(2, "Short page.")], 300, 50)
    assert all(len(c.text) <= 300 for c in chunks)
    assert chunks[-1].page == 2 and chunks[-1].text == "Short page."
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_chunks_overlap():
    text = " ".join(f"word{i}" for i in range(300))
    chunks = chunk_pages([PageText(1, text)], 200, 60)
    assert len(chunks) > 1
    first_tail_word = chunks[0].text.split()[-1]
    assert first_tail_word in chunks[1].text  # overlap carried into next chunk


def test_overlap_must_be_smaller_than_size():
    with pytest.raises(ValueError):
        chunk_pages([PageText(1, "x")], 100, 100)
