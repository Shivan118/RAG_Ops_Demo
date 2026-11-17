"""Request/response shapes for the API (Pydantic validates them for us)."""
from datetime import datetime

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    conversation_id: str | None = None
    doc_ids: list[str] | None = None  # restrict search to these PDFs (None = all)


class Source(BaseModel):
    label: str
    doc_id: str
    filename: str
    page: int
    text: str
    score: float


class AskResponse(BaseModel):
    conversation_id: str
    question: str
    rewritten_query: str | None
    answer: str
    sources: list[Source]
    cache_hit: str | None
    llm: str
    latency_ms: int


class DocumentInfo(BaseModel):
    doc_id: str
    filename: str
    pages: int
    chunks: int
    status: str | None = None


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    sources: list[Source] | None
    cache_hit: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationOut(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
