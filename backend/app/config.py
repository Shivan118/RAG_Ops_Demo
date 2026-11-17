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

    # --- Embeddings / reranking ---------------------------------------------
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    reranker_enabled: bool = True
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"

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
    # Optional hard guardrail. Cross-encoder scores are logits (~ -11 ... +10), but they
    # are NOT calibrated across domains: on resumes, tables or bullet lists even the
    # correct chunk can score ~ -11. So by default (None) the reranker only ORDERS
    # chunks and the LLM decides "not found". Set e.g. -8 to skip the LLM on clearly
    # off-topic questions once you've checked scores on your own documents.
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
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
