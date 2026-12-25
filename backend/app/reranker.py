"""Step 6 (advanced RAG): RERANKING with an LLM ("LLM-as-a-judge" reranker).

Retrieval is fast but rough: the question and each chunk are embedded
separately and compared by vector distance. A reranker reads the question AND
each candidate together and judges how well the chunk actually answers it.

Here an OpenAI model scores every candidate 0-10 in ONE call (JSON output),
then we keep the best few. Pattern: "retrieve wide (cheap), rerank narrow (smart)".
If the reranker call fails for any reason, we fall back to the retrieval (RRF)
order instead of failing the user's request.
"""
import json
import logging
from typing import Protocol

from app.config import Settings
from app.prompts import RERANK_SYSTEM_PROMPT, RERANK_USER_TEMPLATE
from app.vector_store import RetrievedChunk

log = logging.getLogger(__name__)


class Reranker(Protocol):
    def rerank(self, query: str, chunks: list[RetrievedChunk], top_n: int) -> list[RetrievedChunk]: ...


class LLMReranker:
    def __init__(self, api_key: str, model: str, max_candidates: int = 15,
                 max_chars: int = 700, client=None):
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=api_key, timeout=60, max_retries=2)
        self.client = client
        self.model = model
        self.max_candidates = max_candidates
        self.max_chars = max_chars

    def _prompt(self, query: str, chunks: list[RetrievedChunk]) -> str:
        # The file name works as a "contextual header": a chunk of "Swikruti's Resume.pdf"
        # rarely repeats her name, but the file name tells the model whose resume it is.
        passages = "\n\n".join(
            f"[{i}] (file: {c.filename}, page {c.page})\n{c.text[: self.max_chars]}"
            for i, c in enumerate(chunks, start=1)
        )
        return RERANK_USER_TEMPLATE.format(question=query, passages=passages, n=len(chunks))

    def _scores(self, query: str, chunks: list[RetrievedChunk]) -> dict[int, float]:
        resp = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": RERANK_SYSTEM_PROMPT},
                {"role": "user", "content": self._prompt(query, chunks)},
            ],
        )
        data = json.loads(resp.choices[0].message.content or "{}")
        scores = {}
        for item in data.get("scores", []):
            try:
                scores[int(item["id"])] = max(0.0, min(10.0, float(item["score"])))
            except (KeyError, TypeError, ValueError):
                continue  # ignore malformed entries
        return scores

    def rerank(self, query: str, chunks: list[RetrievedChunk], top_n: int) -> list[RetrievedChunk]:
        candidates = chunks[: self.max_candidates]  # already in RRF order: best first
        if not candidates:
            return []
        try:
            scores = self._scores(query, candidates)
        except Exception as exc:  # network, quota, bad JSON... never fail the request here
            log.warning("LLM rerank failed, keeping retrieval order: %s", exc)
            return candidates[:top_n]
        for i, chunk in enumerate(candidates, start=1):
            chunk.score = scores.get(i, 0.0)  # a passage the model skipped counts as irrelevant
            chunk.scores["rerank"] = chunk.score
        # sorted() is stable, so equal scores keep their retrieval (RRF) order.
        return sorted(candidates, key=lambda c: c.score, reverse=True)[:top_n]


class PassthroughReranker:
    """Used when reranking is disabled (or offline): keeps the retrieval (RRF) order."""

    def rerank(self, query: str, chunks: list[RetrievedChunk], top_n: int) -> list[RetrievedChunk]:
        return chunks[:top_n]


def build_reranker(settings: Settings) -> Reranker:
    if not settings.reranker_enabled or settings.llm_provider.lower() == "mock":
        return PassthroughReranker()
    return LLMReranker(settings.openai_api_key, settings.reranker_model, settings.rerank_candidates)
