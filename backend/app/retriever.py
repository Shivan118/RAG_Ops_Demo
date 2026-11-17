"""Step 5 (advanced RAG): HYBRID retrieval = vector search + keyword (BM25) search.

- Vector search understands meaning ("car" ~ "automobile") but can miss exact
  terms like product codes, names or numbers.
- BM25 keyword search nails exact terms but misses paraphrases.

We run both and merge the ranked lists with Reciprocal Rank Fusion (RRF):
    score(chunk) = sum over lists of 1 / (k + rank_in_list)
RRF only looks at ranks, so we don't need to make the two score scales comparable.
"""
import re

from rank_bm25 import BM25Plus

from app.embeddings import Embedder
from app.vector_store import RetrievedChunk, VectorStore

_STOPWORDS = set(
    "a an and are as at be by for from has have in is it its of on or that the this to was were "
    "what when where which who why how with does do did can i you we they".split()
)


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOPWORDS]


def reciprocal_rank_fusion(
    ranked_lists: list[list[RetrievedChunk]], k: int = 60
) -> list[RetrievedChunk]:
    fused: dict[str, RetrievedChunk] = {}
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, chunk in enumerate(ranked, start=1):
            scores[chunk.id] = scores.get(chunk.id, 0.0) + 1.0 / (k + rank)
            if chunk.id in fused:
                fused[chunk.id].scores.update(chunk.scores)  # keep both vector & bm25 scores
            else:
                fused[chunk.id] = chunk
    for cid, chunk in fused.items():
        chunk.score = scores[cid]
        chunk.scores["rrf"] = scores[cid]
    return sorted(fused.values(), key=lambda c: c.score, reverse=True)


class HybridRetriever:
    def __init__(self, store: VectorStore, embedder: Embedder):
        self.store = store
        self.embedder = embedder
        # BM25Plus (not classic BM25Okapi): Okapi's IDF can hit 0 on small corpora,
        # e.g. a term found in 1 of 2 chunks would score nothing.
        self._bm25: BM25Plus | None = None
        self._bm25_chunks: list[RetrievedChunk] = []
        self._bm25_tokens: list[set[str]] = []

    def invalidate(self) -> None:
        """Call after documents are added/removed so BM25 is rebuilt lazily."""
        self._bm25 = None

    def _ensure_bm25(self) -> None:
        if self._bm25 is None:
            self._bm25_chunks = self.store.all_chunks()
            corpus = [tokenize(c.text) for c in self._bm25_chunks]
            self._bm25_tokens = [set(toks) for toks in corpus]
            self._bm25 = BM25Plus(corpus) if corpus else None

    def keyword_search(
        self, query: str, top_k: int, doc_ids: list[str] | None = None
    ) -> list[RetrievedChunk]:
        self._ensure_bm25()
        tokens = tokenize(query)
        if self._bm25 is None or not tokens:
            return []
        query_tokens = set(tokens)
        scores = self._bm25.get_scores(tokens)
        ranked = sorted(
            zip(self._bm25_chunks, self._bm25_tokens, scores), key=lambda x: x[2], reverse=True
        )
        results = []
        for chunk, chunk_tokens, score in ranked:
            if not query_tokens & chunk_tokens:  # keyword search must share at least one term
                continue
            if doc_ids and chunk.doc_id not in doc_ids:
                continue
            results.append(
                RetrievedChunk(
                    id=chunk.id, text=chunk.text, doc_id=chunk.doc_id, filename=chunk.filename,
                    page=chunk.page, score=float(score), scores={"bm25": float(score)},
                )
            )
            if len(results) >= top_k:
                break
        return results

    def retrieve(
        self, query: str, top_k: int, doc_ids: list[str] | None = None
    ) -> list[RetrievedChunk]:
        query_vec = self.embedder.embed([query])[0]
        vector_hits = self.store.search(query_vec, top_k, doc_ids)
        keyword_hits = self.keyword_search(query, top_k, doc_ids)
        return reciprocal_rank_fusion([vector_hits, keyword_hits])
