"""Exact + semantic answer cache."""
import time

from app.cache import SemanticCache, normalize_query


def test_normalize_query():
    assert normalize_query("  What is RAG?? ") == "what is rag"


def test_exact_hit_ignores_case_and_punctuation():
    cache = SemanticCache()
    cache.set("What is RAG?", [1.0, 0.0], {"answer": "A"})
    value, kind = cache.get("what is rag", [0.0, 1.0])  # different vector, same text
    assert value == {"answer": "A"} and kind == "exact"


def test_semantic_hit_and_miss():
    cache = SemanticCache(threshold=0.9)
    cache.set("Explain RAG", [1.0, 0.0], {"answer": "A"})
    assert cache.get("Describe RAG", [0.99, 0.05])[1] == "semantic"
    assert cache.get("Unrelated question", [0.0, 1.0]) is None
    assert cache.stats() == {"entries": 1, "hits": 1, "misses": 1}


def test_scope_isolation():
    cache = SemanticCache()
    cache.set("q", [1.0], {"answer": "doc1"}, doc_ids=["doc1"])
    assert cache.get("q", [1.0], doc_ids=["doc2"]) is None
    assert cache.get("q", [1.0], doc_ids=["doc1"]) is not None


def test_ttl_expiry():
    cache = SemanticCache(ttl_seconds=0)
    cache.set("q", [1.0], {"answer": "A"})
    time.sleep(0.01)
    assert cache.get("q", [1.0]) is None


def test_lru_eviction():
    cache = SemanticCache(max_entries=2)
    cache.set("one", [1.0, 0.0, 0.0], {"a": 1})
    cache.set("two", [0.0, 1.0, 0.0], {"a": 2})
    cache.get("one", [1.0, 0.0, 0.0])  # touch "one" so "two" is least recently used
    cache.set("three", [0.0, 0.0, 1.0], {"a": 3})
    assert cache.get("two", [0.0, 1.0, 0.0]) is None
    assert cache.get("one", [1.0, 0.0, 0.0]) is not None
