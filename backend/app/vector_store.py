"""Step 4: store chunk vectors in ChromaDB and search them.

Chroma persists to disk (CHROMA_DIR), so documents survive restarts.
We pass in our own embeddings rather than letting Chroma compute them, which
keeps the embedding model under our control.
"""
from dataclasses import dataclass, field

import chromadb

from app.chunker import Chunk


@dataclass
class RetrievedChunk:
    id: str
    text: str
    doc_id: str
    filename: str
    page: int
    score: float = 0.0  # meaning depends on stage: similarity, RRF, or rerank score
    scores: dict = field(default_factory=dict)  # per-stage scores, handy for debugging


class VectorStore:
    def __init__(self, persist_dir: str | None, collection_name: str):
        # persist_dir=None gives an in-memory DB (used by tests)
        self.client = (
            chromadb.PersistentClient(path=persist_dir)
            if persist_dir
            else chromadb.EphemeralClient()
        )
        self.collection = self.client.get_or_create_collection(
            name=collection_name, metadata={"hnsw:space": "cosine"}
        )

    def add_chunks(
        self, doc_id: str, filename: str, chunks: list[Chunk], embeddings: list[list[float]]
    ) -> None:
        self.collection.upsert(
            ids=[f"{doc_id}:{c.chunk_index}" for c in chunks],
            documents=[c.text for c in chunks],
            embeddings=embeddings,
            metadatas=[
                {"doc_id": doc_id, "filename": filename, "page": c.page, "chunk_index": c.chunk_index}
                for c in chunks
            ],
        )

    def search(
        self, query_embedding: list[float], top_k: int, doc_ids: list[str] | None = None
    ) -> list[RetrievedChunk]:
        if self.count() == 0:
            return []
        where = {"doc_id": {"$in": doc_ids}} if doc_ids else None
        res = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=min(top_k, self.count()),
            where=where,
        )
        results = []
        for id_, text, meta, dist in zip(
            res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]
        ):
            sim = 1.0 - dist  # cosine distance -> similarity
            results.append(
                RetrievedChunk(
                    id=id_, text=text, doc_id=meta["doc_id"], filename=meta["filename"],
                    page=int(meta["page"]), score=sim, scores={"vector": sim},
                )
            )
        return results

    def all_chunks(self, doc_ids: list[str] | None = None) -> list[RetrievedChunk]:
        """Return every stored chunk (used to build the keyword/BM25 index)."""
        where = {"doc_id": {"$in": doc_ids}} if doc_ids else None
        res = self.collection.get(where=where, include=["documents", "metadatas"])
        return [
            RetrievedChunk(
                id=id_, text=text, doc_id=meta["doc_id"],
                filename=meta["filename"], page=int(meta["page"]),
            )
            for id_, text, meta in zip(res["ids"], res["documents"], res["metadatas"])
        ]

    def list_documents(self) -> list[dict]:
        res = self.collection.get(include=["metadatas"])
        docs: dict[str, dict] = {}
        pages: dict[str, set] = {}
        for meta in res["metadatas"]:
            d = docs.setdefault(
                meta["doc_id"], {"doc_id": meta["doc_id"], "filename": meta["filename"], "chunks": 0}
            )
            d["chunks"] += 1
            pages.setdefault(meta["doc_id"], set()).add(meta["page"])
        for doc_id, d in docs.items():
            d["pages"] = len(pages[doc_id])
        return list(docs.values())

    def has_document(self, doc_id: str) -> bool:
        return bool(self.collection.get(where={"doc_id": doc_id}, limit=1)["ids"])

    def delete_document(self, doc_id: str) -> bool:
        if not self.has_document(doc_id):
            return False
        self.collection.delete(where={"doc_id": doc_id})
        return True

    def count(self) -> int:
        return self.collection.count()
