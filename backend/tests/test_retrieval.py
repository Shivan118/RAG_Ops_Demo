"""Hybrid retrieval, RRF fusion and reranking."""
from app.reranker import PassthroughReranker
from app.retriever import reciprocal_rank_fusion, tokenize
from app.vector_store import RetrievedChunk


def _chunk(id_: str, **scores) -> RetrievedChunk:
    return RetrievedChunk(id=id_, text=id_, doc_id="d", filename="f.pdf", page=1, scores=scores)


def test_tokenize_drops_stopwords_and_punctuation():
    assert tokenize("What is the ATP-synthase?") == ["atp", "synthase"]


def test_rrf_rewards_chunks_found_by_both_retrievers():
    vector = [_chunk("a", vector=0.9), _chunk("b", vector=0.8)]
    keyword = [_chunk("b", bm25=5.0), _chunk("c", bm25=3.0)]
    fused = reciprocal_rank_fusion([vector, keyword])
    assert fused[0].id == "b"  # appears in both lists
    assert {"vector", "bm25", "rrf"} <= fused[0].scores.keys()
    assert {c.id for c in fused} == {"a", "b", "c"}


def test_hybrid_retrieve_finds_relevant_page(pipeline, sample_pdf):
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    results = pipeline.retriever.retrieve("Where does photosynthesis happen?", top_k=5)
    assert results[0].page == 1
    assert "chloroplasts" in results[0].text


def test_keyword_search_matches_exact_term(pipeline, sample_pdf):
    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    hits = pipeline.retriever.keyword_search("ATP", top_k=5)
    assert hits and hits[0].page == 2


def test_doc_filter(pipeline, sample_pdf):
    from tests.conftest import make_pdf

    pipeline.ingest_pdf(sample_pdf, "bio.pdf")
    other = pipeline.ingest_pdf(make_pdf(["Photosynthesis appears here too."]), "other.pdf")
    results = pipeline.retriever.retrieve("photosynthesis", 5, doc_ids=[other["doc_id"]])
    assert results and all(r.doc_id == other["doc_id"] for r in results)


def test_passthrough_reranker_truncates():
    chunks = [_chunk(str(i)) for i in range(10)]
    assert [c.id for c in PassthroughReranker().rerank("q", chunks, 3)] == ["0", "1", "2"]
