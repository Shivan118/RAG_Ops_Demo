"""Central configuration, loaded from environment variables / the .env file.

Every tunable knob of the RAG pipeline lives here so beginners can experiment
by editing .env instead of hunting through code.
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- LLM -----------------------------------------------------------------
    llm_provider: str = "openai"  # "openai" for real answers, "mock" for offline tests
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    llm_temperature: float = 0.1
    llm_max_tokens: int = 700

    # --- Embeddings / reranking (OpenAI; with LLM_PROVIDER=mock both run offline) ---
    embedding_model: str = "text-embedding-3-small"  # 1536-dim vectors
    embedding_batch_size: int = 96  # texts per embeddings API call during ingestion
    reranker_enabled: bool = True
    reranker_model: str = "gpt-4o-mini"  # LLM that scores candidate chunks 0-10
    rerank_candidates: int = 15  # how many fused candidates the LLM reranker reads

    # --- Storage -------------------------------------------------------------
    chroma_dir: str = str(BACKEND_DIR / "data" / "chroma")
    chroma_collection: str = "pdf_chunks"
    upload_dir: str = str(BACKEND_DIR / "data" / "uploads")
    database_url: str = "postgresql+psycopg://rag:rag@localhost:5432/rag_chatbot"

    # --- Chunking ------------------------------------------------------------
    chunk_size: int = 800  # characters
    chunk_overlap: int = 150

    # --- Retrieval -----------------------------------------------------------
    retrieval_top_k: int = 20  # candidates fetched from EACH retriever (vector + BM25)
    rerank_top_n: int = 5  # chunks finally sent to the LLM
    # Optional hard guardrail on the LLM reranker's 0-10 relevance scores. Off (None)
    # by default: the reranker only ORDERS chunks and the answering LLM decides
    # "not found". Set e.g. 2 to skip the answer call when nothing looks relevant.
    min_relevance_score: float | None = None
    history_turns: int = 4  # previous Q/A pairs used for query rewriting

    # --- Cache ---------------------------------------------------------------
    cache_enabled: bool = True
    cache_ttl_seconds: int = 3600
    cache_max_entries: int = 500
    semantic_cache_threshold: float = 0.95  # cosine similarity for "same question"

    # --- Upload limits / API -------------------------------------------------
    max_upload_mb: int = 25
    cors_origins: str = "http://localhost:5173"

    @property
    def collection_name(self) -> str:
        """One Chroma collection per embedding model: vectors from different models
        have different sizes/meanings and must never be mixed in one index."""
        model = "mock" if self.llm_provider.lower() == "mock" else self.embedding_model
        slug = "".join(c if c.isalnum() else "_" for c in model.lower())
        return f"{self.chroma_collection}__{slug}"[:63]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
