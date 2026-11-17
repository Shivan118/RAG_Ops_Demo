"""Shared test fixtures.

Tests run fully offline: no model downloads, no OpenAI, no PostgreSQL.
- FakeEmbedder: deterministic bag-of-words vectors (similar words -> similar vectors)
- MockLLMClient: the app's own offline LLM
- SQLite in-memory DB instead of Postgres (same SQLAlchemy code)
- In-memory ChromaDB
"""
import hashlib
import uuid

import pymupdf as fitz
import numpy as np
import pytest

from app.cache import SemanticCache
from app.config import Settings
from app.database import ConversationStore
from app.llm import MockLLMClient
from app.rag_pipeline import RAGPipeline
from app.reranker import PassthroughReranker
from app.retriever import tokenize
from app.vector_store import VectorStore

DIM = 256


class FakeEmbedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = np.zeros(DIM, dtype=np.float32)
            for tok in tokenize(text):
                vec[int(hashlib.md5(tok.encode()).hexdigest(), 16) % DIM] += 1.0
            norm = np.linalg.norm(vec)
            out.append((vec / norm if norm else vec).tolist())
        return out


def make_pdf(pages: list[str]) -> bytes:
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(fitz.Rect(50, 50, 550, 800), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def sample_pdf() -> bytes:
    return make_pdf([
        "Photosynthesis is the process by which green plants convert sunlight into chemical "
        "energy. It takes place in the chloroplasts.",
        "The mitochondria is the powerhouse of the cell. It produces ATP through cellular "
        "respiration.",
    ])


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None, llm_provider="mock", database_url="sqlite://",
        chroma_dir=str(tmp_path / "chroma"), upload_dir=str(tmp_path / "uploads"),
        reranker_enabled=False, chunk_size=300, chunk_overlap=50,
    )


@pytest.fixture
def pipeline(settings) -> RAGPipeline:
    conversations = ConversationStore("sqlite://")
    conversations.init_schema()
    return RAGPipeline(
        settings=settings,
        store=VectorStore(None, f"test_{uuid.uuid4().hex}"),  # fresh in-memory collection
        embedder=FakeEmbedder(),
        reranker=PassthroughReranker(),
        llm=MockLLMClient(),
        conversations=conversations,
        cache=SemanticCache(threshold=0.95),
    )
