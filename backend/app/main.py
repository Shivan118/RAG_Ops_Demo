"""FastAPI application: the HTTP layer the React frontend talks to.

Run:  uvicorn app.main:app --reload --port 8000
Docs: http://localhost:8000/docs  (interactive Swagger UI)

Endpoints are plain `def` (not `async def`) on purpose: embedding, reranking
and OpenAI calls are blocking, and FastAPI runs `def` endpoints in a thread
pool so one slow request doesn't freeze the server.
"""
import json
import logging
import queue
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app.cache import SemanticCache
from app.config import Settings, get_settings
from app.database import ConversationStore
from app.embeddings import build_embedder
from app.exceptions import NotFoundError, RAGError
from app.llm import build_llm
from app.rag_pipeline import RAGPipeline
from app.reranker import build_reranker
from app.schemas import AskRequest, AskResponse, ConversationOut, DocumentInfo, MessageOut
from app.vector_store import VectorStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("rag")


def build_pipeline(settings: Settings) -> RAGPipeline:
    """Create every component from settings (the 'composition root')."""
    conversations = ConversationStore(settings.database_url)
    conversations.init_schema()
    return RAGPipeline(
        settings=settings,
        store=VectorStore(settings.chroma_dir, settings.collection_name),
        embedder=build_embedder(settings),
        reranker=build_reranker(settings),
        llm=build_llm(settings),
        conversations=conversations,
        cache=SemanticCache(
            settings.cache_ttl_seconds, settings.cache_max_entries, settings.semantic_cache_threshold
        ),
    )


def create_app(pipeline: RAGPipeline | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Load models + connect to DBs once at startup (tests inject a ready pipeline).
        app.state.pipeline = pipeline or build_pipeline(settings)
        log.info("RAG backend ready (llm=%s)", app.state.pipeline.llm.name)
        yield

    app = FastAPI(title="PDF RAG Chatbot", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origin_list,
        allow_methods=["*"], allow_headers=["*"],
    )

    @app.exception_handler(RAGError)
    async def rag_error_handler(request: Request, exc: RAGError):
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        log.exception("Unhandled error on %s", request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    def rag(request: Request) -> RAGPipeline:
        return request.app.state.pipeline

    # ---------------------------------------------------------------- health
    @app.get("/api/health")
    def health(request: Request):
        p = rag(request)
        return {"status": "ok", "llm": p.llm.name, "chunks_indexed": p.store.count()}

    # Kubernetes probes. "live" = the process is responsive (restart it if not);
    # "ready" = it can serve traffic right now (dependencies reachable).
    @app.get("/api/health/live")
    def live():
        return {"status": "alive"}

    @app.get("/api/health/ready")
    def ready(request: Request):
        p = rag(request)
        try:
            p.conversations.ping()
            chunks = p.store.count()
        except Exception as exc:
            log.warning("Readiness check failed: %s", exc)
            return JSONResponse(status_code=503, content={"status": "not ready", "detail": str(exc)[:200]})
        return {"status": "ready", "chunks_indexed": chunks}

    # ------------------------------------------------------------- documents
    @app.post("/api/documents", response_model=DocumentInfo)
    def upload_document(request: Request, file: UploadFile = File(...)):
        if not (file.filename or "").lower().endswith(".pdf"):
            raise HTTPException(400, "Only .pdf files are supported.")
        data = file.file.read(settings.max_upload_mb * 1024 * 1024 + 1)
        if len(data) > settings.max_upload_mb * 1024 * 1024:
            raise HTTPException(413, f"File is larger than {settings.max_upload_mb} MB.")
        if not data:
            raise HTTPException(400, "Uploaded file is empty.")
        return rag(request).ingest_pdf(data, file.filename)

    @app.get("/api/documents", response_model=list[DocumentInfo])
    def list_documents(request: Request):
        return rag(request).store.list_documents()

    @app.delete("/api/documents/{doc_id}", status_code=204)
    def delete_document(doc_id: str, request: Request):
        rag(request).delete_document(doc_id)

    # ------------------------------------------------------------------ chat
    @app.post("/api/chat", response_model=AskResponse)
    def chat(body: AskRequest, request: Request):
        question = body.question.strip()
        if not question:
            raise HTTPException(400, "Question must not be blank.")
        return rag(request).ask(question, body.conversation_id, body.doc_ids)

    @app.post("/api/chat/stream")
    def chat_stream(body: AskRequest, request: Request):
        """Same as /api/chat, but streams one Server-Sent Event per pipeline step
        (used by the Pipeline Inspector page), then a final "result" event.

        The pipeline runs in a worker thread and pushes events into a queue;
        the response generator forwards each one to the browser as it arrives.
        """
        question = body.question.strip()
        if not question:
            raise HTTPException(400, "Question must not be blank.")
        pipeline = rag(request)
        events: queue.Queue = queue.Queue()

        def worker():
            try:
                result = pipeline.ask(question, body.conversation_id, body.doc_ids, on_event=events.put)
                events.put({"type": "result", "result": result})
            except RAGError as exc:
                events.put({"type": "error", "detail": str(exc)})
            except Exception:
                log.exception("Unhandled error in streamed chat")
                events.put({"type": "error", "detail": "Internal server error."})
            finally:
                events.put(None)  # end-of-stream marker

        threading.Thread(target=worker, daemon=True).start()

        def stream():
            while (event := events.get()) is not None:
                yield f"data: {json.dumps(event, default=str)}\n\n"

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # --------------------------------------------------------- conversations
    @app.get("/api/conversations", response_model=list[ConversationOut])
    def list_conversations(request: Request):
        return rag(request).conversations.list_conversations()

    @app.get("/api/conversations/{conversation_id}/messages", response_model=list[MessageOut])
    def get_messages(conversation_id: str, request: Request):
        store = rag(request).conversations
        if not store.get_conversation(conversation_id):
            raise NotFoundError(f"Conversation {conversation_id} not found.")
        return store.get_messages(conversation_id)

    @app.delete("/api/conversations/{conversation_id}", status_code=204)
    def delete_conversation(conversation_id: str, request: Request):
        if not rag(request).conversations.delete_conversation(conversation_id):
            raise NotFoundError(f"Conversation {conversation_id} not found.")

    # ----------------------------------------------------------------- cache
    @app.get("/api/cache/stats")
    def cache_stats(request: Request):
        return rag(request).cache.stats()

    @app.delete("/api/cache", status_code=204)
    def clear_cache(request: Request):
        rag(request).cache.clear()

    return app


app = create_app()
