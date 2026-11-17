"""Step 3: turn text into vectors (embeddings).

all-MiniLM-L6-v2 maps any text to a 384-number vector; texts with similar
meaning end up close together. We normalise vectors so a dot product equals
cosine similarity. The model downloads (~90 MB) on first use and runs on CPU.
"""
from functools import lru_cache
from typing import Protocol


class Embedder(Protocol):
    """Anything with an `embed` method works (lets tests use a fake embedder)."""

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer  # heavy import, load lazily

        self.model = SentenceTransformer(model_name)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = self.model.encode(
            texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False
        )
        return vectors.tolist()


@lru_cache
def get_embedder(model_name: str) -> SentenceTransformerEmbedder:
    return SentenceTransformerEmbedder(model_name)
