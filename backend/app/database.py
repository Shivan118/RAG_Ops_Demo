"""PostgreSQL conversation storage (via SQLAlchemy ORM).

Two tables:
  conversations  - one row per chat thread
  messages       - every user question and assistant answer, with its sources

Storing history lets the user reload past chats AND lets the pipeline rewrite
follow-up questions ("what about its limitations?") using earlier turns.

Tables are created automatically at startup (create_all). In a larger project
you would manage schema changes with Alembic migrations instead.
SQLAlchemy also speaks SQLite, which the tests use so they need no Postgres.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, create_engine, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker
from sqlalchemy.pool import StaticPool


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    title: Mapped[str] = mapped_column(String(200), default="New chat")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="Message.id"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text)
    sources: Mapped[list | None] = mapped_column(JSON, nullable=True)
    cache_hit: Mapped[str | None] = mapped_column(String(20), nullable=True)  # exact/semantic/None
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class ConversationStore:
    """Small repository class: all SQL lives here, the rest of the app calls methods."""

    def __init__(self, database_url: str):
        kwargs: dict = {"pool_pre_ping": True}
        if database_url.startswith("sqlite"):  # test-only path
            # StaticPool shares one connection so an in-memory DB persists across sessions
            kwargs = {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool}
        self.engine = create_engine(database_url, **kwargs)
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False)

    def init_schema(self) -> None:
        Base.metadata.create_all(self.engine)

    def ping(self) -> None:
        """Raise if the database is unreachable (used by the readiness probe)."""
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    def _session(self) -> Session:
        return self.SessionLocal()

    def create_conversation(self, title: str = "New chat") -> Conversation:
        with self._session() as s:
            conv = Conversation(title=title[:200])
            s.add(conv)
            s.commit()
            return conv

    def get_conversation(self, conversation_id: str) -> Conversation | None:
        with self._session() as s:
            return s.get(Conversation, conversation_id)

    def list_conversations(self, limit: int = 50) -> list[Conversation]:
        with self._session() as s:
            stmt = select(Conversation).order_by(Conversation.updated_at.desc()).limit(limit)
            return list(s.scalars(stmt))

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._session() as s:
            conv = s.get(Conversation, conversation_id)
            if not conv:
                return False
            s.delete(conv)
            s.commit()
            return True

    def add_message(
        self, conversation_id: str, role: str, content: str,
        sources: list | None = None, cache_hit: str | None = None,
    ) -> Message:
        with self._session() as s:
            msg = Message(
                conversation_id=conversation_id, role=role, content=content,
                sources=sources, cache_hit=cache_hit,
            )
            s.add(msg)
            conv = s.get(Conversation, conversation_id)
            conv.updated_at = _now()
            if role == "user" and conv.title == "New chat":
                conv.title = content[:60]  # first question becomes the title
            s.commit()
            return msg

    def get_messages(self, conversation_id: str, limit: int | None = None) -> list[Message]:
        """Messages oldest-first; with `limit`, only the most recent ones."""
        with self._session() as s:
            stmt = select(Message).where(Message.conversation_id == conversation_id)
            if limit:
                stmt = stmt.order_by(Message.id.desc()).limit(limit)
                return list(reversed(list(s.scalars(stmt))))
            return list(s.scalars(stmt.order_by(Message.id)))
