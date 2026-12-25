"""Step 3: turn text into vectors (embeddings).

An embedding model maps any text to a list of numbers; texts with similar
meaning end up close together, which is what vector search relies on.

- OpenAIEmbedder (default): OpenAI's text-embedding-3-small, 1536 numbers per
  text. Runs on OpenAI's servers, so there is no local model or GPU/PyTorch,
  and the backend stays small. Costs a tiny amount per call.
- HashEmbedder (LLM_PROVIDER=mock): a deterministic bag-of-words vector, fully
  offline. Good enough for tests and wiring up the UI, NOT for real search quality.

Both return unit-length vectors, so a dot product equals cosine similarity.
"""
import hashlib
import math
import re
from typing import Protocol

from app.config import Settings
from app.exceptions import LLMError


class Embedder(Protocol):
    """Anything with an `embed` method works (lets tests inject fakes)."""

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _unit(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm else vec


class OpenAIEmbedder:
    def __init__(self, api_key: str, model: str, batch_size: int = 96, client=None):
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=api_key, timeout=60, max_retries=2)
        self.client = client
        self.model = model
        self.batch_size = batch_size

    def embed(self, texts: list[str]) -> list[list[float]]:
        import openai

        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            # The API rejects empty strings, so send a single space instead.
            batch = [t if t.strip() else " " for t in texts[start : start + self.batch_size]]
            try:
                resp = self.client.embeddings.create(model=self.model, input=batch)
            except openai.AuthenticationError as exc:
                raise LLMError("OpenAI rejected the API key (embeddings). Check OPENAI_API_KEY.") from exc
            except openai.RateLimitError as exc:
                raise LLMError("OpenAI rate limit or quota exceeded (embeddings).") from exc
            except openai.APIError as exc:
                raise LLMError(f"OpenAI embeddings error: {exc}") from exc
            # Results carry an index; sort to be safe, then normalise.
            vectors.extend(_unit(d.embedding) for d in sorted(resp.data, key=lambda d: d.index))
        return vectors


class HashEmbedder:
    """Offline stand-in: hashes each word into one of `dim` buckets."""

    def __init__(self, dim: int = 256):
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            for tok in re.findall(r"[a-z0-9]+", text.lower()):
                vec[int(hashlib.md5(tok.encode()).hexdigest(), 16) % self.dim] += 1.0
            out.append(_unit(vec))
        return out


def build_embedder(settings: Settings) -> Embedder:
    if settings.llm_provider.lower() == "mock":
        return HashEmbedder()
    if not settings.openai_api_key:
        raise LLMError("OPENAI_API_KEY is empty; it is needed for embeddings. Set it, or use LLM_PROVIDER=mock.")
    return OpenAIEmbedder(settings.openai_api_key, settings.embedding_model, settings.embedding_batch_size)
