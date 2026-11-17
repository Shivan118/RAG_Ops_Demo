"""The RAG pipeline: wires every component together.

INGEST  PDF bytes -> pages -> chunks -> embeddings -> ChromaDB
ASK     question
          -> (1) query rewriting using chat history     [advanced: conversational RAG]
          -> (2) cache lookup (exact, then semantic)     [skip the LLM on repeats]
          -> (3) hybrid retrieval: vector + BM25 + RRF   [advanced: hybrid search]
          -> (4) cross-encoder reranking                 [advanced: reranking]
          -> (5) relevance guardrail                     [advanced: refuse when unsure]
          -> (6) LLM answer with [S#] citations          [grounded generation]
          -> (7) save to cache + PostgreSQL
"""
import hashlib
import logging
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from app.cache import SemanticCache
from app.chunker import chunk_pages
from app.config import Settings
from app.database import ConversationStore
from app.embeddings import Embedder
from app.exceptions import NoDocumentsError, NotFoundError
from app.llm import LLMClient
from app.pdf_loader import extract_pages
from app.prompts import (
    ANSWER_SYSTEM_PROMPT, ANSWER_USER_TEMPLATE, NOT_FOUND_ANSWER,
    REWRITE_SYSTEM_PROMPT, REWRITE_USER_TEMPLATE,
)
from app.reranker import Reranker
from app.retriever import HybridRetriever, reciprocal_rank_fusion, tokenize
from app.vector_store import RetrievedChunk, VectorStore

log = logging.getLogger(__name__)

# Steps skipped when the answer comes from the cache.
_RETRIEVAL_STEPS = ("vector_search", "keyword_search", "fusion", "rerank", "guardrail", "prompt", "llm")


class Tracer:
    """Reports each pipeline step as it runs: {"type": "step", "id", "status", "duration_ms", "data"}.

    With no callback it does nothing, so the normal /api/chat path pays no cost.
    """

    def __init__(self, emit: Callable[[dict], None] | None = None):
        self.emit = emit or (lambda event: None)

    @contextmanager
    def step(self, step_id: str):
        self.emit({"type": "step", "id": step_id, "status": "running"})
        info: dict = {}
        t0 = time.perf_counter()
        try:
            yield info  # the step fills `info` with whatever is worth showing
        except Exception as exc:
            self.emit({"type": "step", "id": step_id, "status": "error",
                       "duration_ms": _ms(t0), "data": {"error": str(exc)}})
            raise
        self.emit({"type": "step", "id": step_id, "status": "done",
                   "duration_ms": _ms(t0), "data": info})

    def skip(self, *step_ids: str, reason: str) -> None:
        for step_id in step_ids:
            self.emit({"type": "step", "id": step_id, "status": "skipped", "data": {"reason": reason}})


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


def _snapshot(chunks: list[RetrievedChunk], score_key: str, extra: tuple = (), limit: int = 10) -> list[dict]:
    """Copy the interesting bits of each chunk NOW (later stages overwrite scores)."""
    return [
        {
            "rank": i, "id": c.id, "filename": c.filename, "page": c.page,
            "score": round(c.scores.get(score_key, c.score), 4),
            **{k: round(c.scores[k], 4) for k in extra if k in c.scores},
            "text": c.text[:220],
        }
        for i, c in enumerate(chunks[:limit], start=1)
    ]


def build_context(chunks: list[RetrievedChunk]) -> str:
    """Label each chunk [S1], [S2]... so the LLM can cite it."""
    return "\n\n".join(
        f"[S{i}] ({c.filename}, page {c.page})\n{c.text}" for i, c in enumerate(chunks, start=1)
    )


def to_sources(chunks: list[RetrievedChunk]) -> list[dict]:
    return [
        {
            "label": f"S{i}", "doc_id": c.doc_id, "filename": c.filename, "page": c.page,
            "text": c.text, "score": round(c.score, 4),
        }
        for i, c in enumerate(chunks, start=1)
    ]


class RAGPipeline:
    def __init__(
        self, settings: Settings, store: VectorStore, embedder: Embedder, reranker: Reranker,
        llm: LLMClient, conversations: ConversationStore, cache: SemanticCache,
    ):
        self.settings = settings
        self.store = store
        self.embedder = embedder
        self.reranker = reranker
        self.llm = llm
        self.conversations = conversations
        self.cache = cache
        self.retriever = HybridRetriever(store, embedder)

    # ------------------------------------------------------------------ ingest
    def ingest_pdf(self, pdf_bytes: bytes, filename: str) -> dict:
        # Same file content -> same id, so re-uploading a PDF is a no-op.
        doc_id = hashlib.sha256(pdf_bytes).hexdigest()[:16]
        if self.store.has_document(doc_id):
            docs = {d["doc_id"]: d for d in self.store.list_documents()}
            return {**docs[doc_id], "status": "already_indexed"}

        pages = extract_pages(pdf_bytes)
        chunks = chunk_pages(pages, self.settings.chunk_size, self.settings.chunk_overlap)
        embeddings = self.embedder.embed([c.text for c in chunks])
        self.store.add_chunks(doc_id, filename, chunks, embeddings)

        upload_dir = Path(self.settings.upload_dir)
        upload_dir.mkdir(parents=True, exist_ok=True)
        (upload_dir / f"{doc_id}.pdf").write_bytes(pdf_bytes)

        self._on_documents_changed()
        log.info("Indexed %s: %d pages, %d chunks", filename, len(pages), len(chunks))
        return {
            "doc_id": doc_id, "filename": filename, "pages": len(pages),
            "chunks": len(chunks), "status": "indexed",
        }

    def delete_document(self, doc_id: str) -> None:
        if not self.store.delete_document(doc_id):
            raise NotFoundError(f"Document {doc_id} not found.")
        (Path(self.settings.upload_dir) / f"{doc_id}.pdf").unlink(missing_ok=True)
        self._on_documents_changed()

    def _on_documents_changed(self) -> None:
        self.retriever.invalidate()  # BM25 index must include/exclude the new chunks
        self.cache.clear()  # cached answers may now be incomplete or wrong

    # --------------------------------------------------------------------- ask
    def rewrite_query(self, question: str, history: list) -> str:
        """Turn a follow-up ("and its price?") into a standalone search query."""
        if not history:
            return question
        history_text = "\n".join(f"{m.role}: {m.content[:500]}" for m in history)
        try:
            rewritten = self.llm.chat(
                REWRITE_SYSTEM_PROMPT,
                REWRITE_USER_TEMPLATE.format(history=history_text, question=question),
            ).strip()
            return rewritten or question
        except Exception as exc:  # rewriting is an optimisation; never fail the request on it
            log.warning("Query rewrite failed, using original question: %s", exc)
            return question

    def ask(
        self, question: str, conversation_id: str | None = None,
        doc_ids: list[str] | None = None, on_event: Callable[[dict], None] | None = None,
    ) -> dict:
        """Answer a question. `on_event` (optional) receives a live event per pipeline
        step - the Pipeline Inspector page streams these to visualise the run."""
        start = time.perf_counter()
        trace = Tracer(on_event)
        if self.store.count() == 0:
            raise NoDocumentsError("No documents indexed yet. Upload a PDF first.")

        # (0) conversation + history from PostgreSQL
        with trace.step("history") as info:
            if conversation_id:
                if not self.conversations.get_conversation(conversation_id):
                    raise NotFoundError(f"Conversation {conversation_id} not found.")
            else:
                conversation_id = self.conversations.create_conversation().id
            history = self.conversations.get_messages(
                conversation_id, limit=self.settings.history_turns * 2
            )
            self.conversations.add_message(conversation_id, "user", question)
            info.update(conversation_id=conversation_id, previous_messages=len(history),
                        history=[{"role": m.role, "content": m.content[:200]} for m in history])

        # (1) rewrite follow-ups into standalone questions
        with trace.step("rewrite") as info:
            search_query = self.rewrite_query(question, history)
            info.update(original=question, rewritten=search_query,
                        changed=search_query != question, used_llm=bool(history))
            if not history:
                info["note"] = "No chat history yet, so the question is used as-is (no LLM call)."

        with trace.step("embed") as info:
            query_embedding = self.embedder.embed([search_query])[0]
            info.update(dimensions=len(query_embedding),
                        preview=[round(x, 4) for x in query_embedding[:8]])

        # (2) cache: a repeated (or equivalent) question skips retrieval + LLM entirely
        with trace.step("cache") as info:
            hit = self.cache.get(search_query, query_embedding, doc_ids) if self.settings.cache_enabled else None
            info.update(enabled=self.settings.cache_enabled, hit=hit[1] if hit else None,
                        threshold=self.settings.semantic_cache_threshold, stats=self.cache.stats())
        if hit:
            value, hit_type = hit
            trace.skip(*_RETRIEVAL_STEPS, reason=f"Answer served from cache ({hit_type} match)")
            return self._finish(trace, conversation_id, question, search_query, value["answer"],
                                value["sources"], hit_type, start)

        # (3) hybrid retrieval: vector + BM25, fused with RRF
        top_k = self.settings.retrieval_top_k
        with trace.step("vector_search") as info:
            vector_hits = self.store.search(query_embedding, top_k, doc_ids)
            info.update(top_k=top_k, count=len(vector_hits), hits=_snapshot(vector_hits, "vector"))
        with trace.step("keyword_search") as info:
            keyword_hits = self.retriever.keyword_search(search_query, top_k, doc_ids)
            info.update(tokens=tokenize(search_query), count=len(keyword_hits),
                        hits=_snapshot(keyword_hits, "bm25"))
        with trace.step("fusion") as info:
            candidates = reciprocal_rank_fusion([vector_hits, keyword_hits])
            info.update(count=len(candidates), hits=_snapshot(candidates, "rrf", extra=("vector", "bm25")))

        # (4) rerank
        with trace.step("rerank") as info:
            top_chunks = self.reranker.rerank(search_query, candidates, self.settings.rerank_top_n)
            info.update(model=type(self.reranker).__name__, kept=len(top_chunks),
                        of=len(candidates), hits=_snapshot(top_chunks, "rerank", extra=("rrf",)))

        # (5) optional guardrail: drop chunks the cross-encoder considers irrelevant
        with trace.step("guardrail") as info:
            threshold = self.settings.min_relevance_score
            before = len(top_chunks)
            if threshold is not None:
                top_chunks = [
                    c for c in top_chunks if "rerank" not in c.scores or c.scores["rerank"] >= threshold
                ]
            info.update(threshold=threshold, before=before, after=len(top_chunks),
                        note="Disabled: the LLM decides relevance." if threshold is None else None)
        if not top_chunks:
            trace.skip("prompt", "llm", reason="No relevant chunks, so the LLM is not called")
            return self._finish(trace, conversation_id, question, search_query, NOT_FOUND_ANSWER,
                                [], None, start)

        # (6) grounded generation
        with trace.step("prompt") as info:
            user_prompt = ANSWER_USER_TEMPLATE.format(context=build_context(top_chunks), question=search_query)
            info.update(system_prompt=ANSWER_SYSTEM_PROMPT, user_prompt=user_prompt,
                        chars=len(ANSWER_SYSTEM_PROMPT) + len(user_prompt),
                        sources=[f"S{i} {c.filename} p.{c.page}" for i, c in enumerate(top_chunks, 1)])
        with trace.step("llm") as info:
            answer = self.llm.chat(ANSWER_SYSTEM_PROMPT, user_prompt)
            info.update(model=self.llm.name, answer=answer)
        sources = to_sources(top_chunks)

        # (7) cache real answers only (not "not found" ones - a new upload may fix those)
        cached = self.settings.cache_enabled and NOT_FOUND_ANSWER not in answer
        if cached:
            self.cache.set(search_query, query_embedding, {"answer": answer, "sources": sources}, doc_ids)
        return self._finish(trace, conversation_id, question, search_query, answer, sources, None,
                            start, stored_in_cache=cached)

    def _finish(
        self, trace: "Tracer", conversation_id: str, question: str, search_query: str, answer: str,
        sources: list[dict], cache_hit: str | None, start: float, stored_in_cache: bool = False,
    ) -> dict:
        with trace.step("save") as info:
            self.conversations.add_message(conversation_id, "assistant", answer, sources, cache_hit)
            info.update(saved_to_postgres=True, stored_in_cache=stored_in_cache)
        return {
            "conversation_id": conversation_id,
            "question": question,
            "rewritten_query": search_query if search_query != question else None,
            "answer": answer,
            "sources": sources,
            "cache_hit": cache_hit,
            "llm": self.llm.name,
            "latency_ms": round((time.perf_counter() - start) * 1000),
        }
