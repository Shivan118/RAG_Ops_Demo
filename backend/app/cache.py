"""Answer cache: repeated questions are served without calling the LLM.

Two levels:
1. EXACT cache    - the normalised question text matches a previous one
                    ("What is RAG?" == "  what is rag ").
2. SEMANTIC cache - the question MEANS the same as a previous one
                    ("What is RAG?" ~ "Explain what RAG is"), detected by
                    cosine similarity of embeddings >= SEMANTIC_CACHE_THRESHOLD.

Entries expire after a TTL, the oldest are evicted when full (LRU), and the
whole cache is cleared whenever documents change (answers could be stale).
Cache keys include the selected document scope, so the same question asked
about different PDFs never collides.

This is an in-process cache - simple and fast. For multiple server instances
you would move it to Redis; the interface would stay the same.
"""
import hashlib
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

import numpy as np


def normalize_query(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", text.lower())
    return " ".join(text.split())


def _unit(embedding: list[float]) -> np.ndarray:
    """Scale a vector to length 1 so a dot product equals cosine similarity."""
    vec = np.asarray(embedding, dtype=np.float32)
    norm = np.linalg.norm(vec)
    return vec / norm if norm else vec


def scope_key(doc_ids: list[str] | None) -> str:
    return ",".join(sorted(doc_ids)) if doc_ids else "*"


@dataclass
class CacheEntry:
    question: str
    embedding: np.ndarray
    scope: str
    value: dict
    created_at: float = field(default_factory=time.time)


class SemanticCache:
    def __init__(self, ttl_seconds: int = 3600, max_entries: int = 500, threshold: float = 0.95):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self.threshold = threshold
        self._entries: OrderedDict[str, CacheEntry] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _key(question: str, scope: str) -> str:
        return hashlib.sha256(f"{scope}|{normalize_query(question)}".encode()).hexdigest()

    def _expired(self, entry: CacheEntry) -> bool:
        return time.time() - entry.created_at > self.ttl

    def get(
        self, question: str, embedding: list[float], doc_ids: list[str] | None = None
    ) -> tuple[dict, str] | None:
        """Return (cached_value, "exact" | "semantic") or None on a miss."""
        scope = scope_key(doc_ids)
        with self._lock:
            # purge expired entries first
            for k in [k for k, e in self._entries.items() if self._expired(e)]:
                del self._entries[k]

            key = self._key(question, scope)
            if key in self._entries:
                self._entries.move_to_end(key)  # mark as recently used
                self.hits += 1
                return self._entries[key].value, "exact"

            query_vec = _unit(embedding)
            best_key, best_sim = None, -1.0
            for k, entry in self._entries.items():
                if entry.scope != scope:
                    continue
                sim = float(np.dot(query_vec, entry.embedding))  # vectors are normalised
                if sim > best_sim:
                    best_key, best_sim = k, sim
            if best_key is not None and best_sim >= self.threshold:
                self._entries.move_to_end(best_key)
                self.hits += 1
                return self._entries[best_key].value, "semantic"

            self.misses += 1
            return None

    def set(
        self, question: str, embedding: list[float], value: dict, doc_ids: list[str] | None = None
    ) -> None:
        scope = scope_key(doc_ids)
        vec = _unit(embedding)
        with self._lock:
            key = self._key(question, scope)
            self._entries[key] = CacheEntry(question, vec, scope, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)  # evict least recently used

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def stats(self) -> dict:
        return {"entries": len(self._entries), "hits": self.hits, "misses": self.misses}
