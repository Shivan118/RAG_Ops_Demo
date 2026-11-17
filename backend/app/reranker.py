"""Step 6 (advanced RAG): RERANKING with a cross-encoder.

Retrieval is fast but rough: the query and each chunk are embedded separately.
A cross-encoder reads the query AND the chunk together, so it judges relevance
far more accurately - but it is too slow to run on the whole corpus.
So we retrieve ~20-40 candidates cheaply, then rerank them and keep the top 5.
"""
from functools import lru_cache
from typing import Protocol

from app.vector_store import RetrievedChunk


class Reranker(Protocol):
    def rerank(self, query: str, chunks: list[RetrievedChunk], top_n: int) -> list[RetrievedChunk]: ...


class CrossEncoderReranker:
    def __init__(self, model_name: str):
        from sentence_transformers import CrossEncoder

        self.model = CrossEncoder(model_name)

    def rerank(self, query: str, chunks: list[RetrievedChunk], top_n: int) -> list[RetrievedChunk]:
        if not chunks:
            return []
        # Prefix the file name ("contextual chunk header"): a chunk of "Swikruti's Resume.pdf"
        # rarely repeats her name, but the file name tells the model whose resume it is.
        pairs = [(query, f"Document: {c.filename}\n{c.text}") for c in chunks]
        scores = self.model.predict(pairs, show_progress_bar=False)
        for chunk, score in zip(chunks, scores):
            chunk.score = float(score)
            chunk.scores["rerank"] = float(score)
        return sorted(chunks, key=lambda c: c.score, reverse=True)[:top_n]


class PassthroughReranker:
    """Used when reranking is disabled: keeps the retrieval (RRF) order."""

    def rerank(self, query: str, chunks: list[RetrievedChunk], top_n: int) -> list[RetrievedChunk]:
        return chunks[:top_n]


@lru_cache
def get_reranker(enabled: bool, model_name: str) -> Reranker:
    return CrossEncoderReranker(model_name) if enabled else PassthroughReranker()
