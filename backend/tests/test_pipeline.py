"""End-to-end pipeline behaviour with offline components."""
import pytest

from app.config import Settings
from app.exceptions import LLMError, NoDocumentsError, NotFoundError
from app.llm import MockLLMClient, build_llm
from app.prompts import NOT_FOUND_ANSWER
from app.vector_store import RetrievedChunk


class CountingLLM(MockLLMClient):
    def __init__(self):
        self.calls = []

    def chat(self, system, user):
        self.calls.append(user)
        return super().chat(system, user)


def test_ingest_is_idempotent(pipeline, sample_pdf):
    first = pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    second = pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    assert first["status"] == "indexed" and first["pages"] == 2
    assert second["status"] == "already_indexed"
    assert pipeline.store.count() == first["chunks"]


def test_ask_without_documents_fails(pipeline):
    with pytest.raises(NoDocumentsError):
        pipeline.ask("anything?")


def test_ask_returns_answer_with_page_citations(pipeline, sample_pdf):
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    result = pipeline.ask("What is the powerhouse of the cell?")
    assert "[S1]" in result["answer"]
    assert result["sources"][0]["page"] == 2
    assert result["sources"][0]["filename"] == "bio.pdf"
    assert result["cache_hit"] is None


def test_repeated_question_is_served_from_cache(pipeline, sample_pdf):
    pipeline.llm = CountingLLM()
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    first = pipeline.ask("What is the powerhouse of the cell?")
    second = pipeline.ask("what is the powerhouse of the cell")  # new conversation, same question
    assert len(pipeline.llm.calls) == 1  # LLM called only once
    assert second["cache_hit"] == "exact"
    assert second["answer"] == first["answer"]


def test_new_upload_clears_cache(pipeline, sample_pdf):
    from tests.conftest import make_pdf

    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    pipeline.ask("What is photosynthesis?")
    pipeline.ingest_pdf(make_pdf(["New content about photosynthesis."]), "new.pdf")
    assert pipeline.ask("What is photosynthesis?")["cache_hit"] is None


def test_follow_up_question_is_rewritten_with_history(pipeline, sample_pdf):
    pipeline.llm = CountingLLM()
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    first = pipeline.ask("What is photosynthesis?")
    pipeline.ask("Where does it happen?", conversation_id=first["conversation_id"])
    rewrite_prompts = [c for c in pipeline.llm.calls if "Standalone question:" in c]
    assert len(rewrite_prompts) == 1 and "What is photosynthesis?" in rewrite_prompts[0]
    messages = pipeline.conversations.get_messages(first["conversation_id"])
    assert [m.role for m in messages] == ["user", "assistant", "user", "assistant"]


def test_unknown_conversation_raises(pipeline, sample_pdf):
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    with pytest.raises(NotFoundError):
        pipeline.ask("hi", conversation_id="does-not-exist")


def test_relevance_guardrail_skips_llm(pipeline, sample_pdf):
    class LowScoreReranker:
        def rerank(self, query, chunks, top_n):
            for c in chunks:
                c.scores["rerank"] = -10.0
            return chunks[:top_n]

    pipeline.llm = CountingLLM()
    pipeline.reranker = LowScoreReranker()
    pipeline.settings.min_relevance_score = -4.0  # guardrail is opt-in
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    result = pipeline.ask("Who won the 1998 football world cup?")
    assert result["answer"] == NOT_FOUND_ANSWER and result["sources"] == []
    assert pipeline.llm.calls == []


def test_guardrail_off_by_default_lets_llm_decide(pipeline, sample_pdf):
    class LowScoreReranker:
        def rerank(self, query, chunks, top_n):
            for c in chunks:
                c.scores["rerank"] = -11.0  # what ms-marco gives resume text
            return chunks[:top_n]

    pipeline.llm = CountingLLM()
    pipeline.reranker = LowScoreReranker()
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    result = pipeline.ask("What is the powerhouse of the cell?")
    assert result["sources"] and len(pipeline.llm.calls) == 1


def test_delete_document(pipeline, sample_pdf):
    doc = pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    pipeline.delete_document(doc["doc_id"])
    assert pipeline.store.count() == 0
    with pytest.raises(NotFoundError):
        pipeline.delete_document(doc["doc_id"])


def test_build_llm_selection():
    assert build_llm(Settings(_env_file=None, llm_provider="mock")).name == "mock"
    with pytest.raises(LLMError):
        build_llm(Settings(_env_file=None, llm_provider="openai", openai_api_key=""))
    with pytest.raises(LLMError):
        build_llm(Settings(_env_file=None, llm_provider="nope"))


def test_mock_llm_quotes_first_source():
    from app.rag_pipeline import build_context

    ctx = build_context([RetrievedChunk("1", "Cats sleep a lot.", "d", "f.pdf", 3)])
    answer = MockLLMClient().chat("sys", f"Excerpts:\n{ctx}\n\nQuestion: q")
    assert "Cats sleep a lot." in answer and "[S1]" in answer


ALL_STEPS = ["history", "rewrite", "embed", "cache", "vector_search", "keyword_search",
             "fusion", "rerank", "guardrail", "prompt", "llm", "save"]


def test_trace_events_cover_every_step_in_order(pipeline, sample_pdf):
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    events = []
    pipeline.ask("What produces ATP?", on_event=events.append)
    done = [e["id"] for e in events if e["status"] == "done"]
    assert done == ALL_STEPS
    vector = next(e for e in events if e["id"] == "vector_search" and e["status"] == "done")
    assert vector["data"]["hits"][0]["page"] == 2 and "duration_ms" in vector


def test_trace_marks_retrieval_skipped_on_cache_hit(pipeline, sample_pdf):
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    pipeline.ask("What produces ATP?")
    events = []
    pipeline.ask("What produces ATP?", on_event=events.append)
    status = {e["id"]: e["status"] for e in events}
    assert status["cache"] == "done" and status["llm"] == "skipped" and status["save"] == "done"
