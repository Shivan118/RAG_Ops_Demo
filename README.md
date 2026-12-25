# PDF RAG Chatbot

A small, beginner-friendly **Retrieval-Augmented Generation (RAG)** chatbot. Upload PDFs, ask questions, and get answers from an OpenAI model that cite the **file and page** they came from.

| Layer | Tech |
|---|---|
| Frontend | React 18 + Vite |
| API | FastAPI (Python 3.11) |
| PDF extraction | PyMuPDF |
| Embeddings | OpenAI `text-embedding-3-small` (1536-dim; offline hash embedder in mock mode) |
| Vector DB | ChromaDB (persistent, on disk) |
| Keyword search | BM25 (`rank-bm25`) |
| Reranking | LLM reranker: `gpt-4o-mini` scores candidates 0-10 (pass-through in mock mode) |
| LLM | OpenAI (`gpt-4o-mini` by default), or `mock` for offline tests |
| Conversation storage | PostgreSQL (SQLAlchemy) |
| Cache | In-memory exact + semantic answer cache |
| Tests | pytest (fully offline) |

**Deployment phases:** local development (this README) → [Phase 2: Docker + Kubernetes on Rancher Desktop](DEPLOYMENT.md) → [Phase 3: CI/CD with GitHub Actions to Azure AKS](AZURE_CICD.md) (paid Azure resources).

---

## 1. Project structure

```
RAG_Development_to_Production_Deployment/
├── docker-compose.yml          # local PostgreSQL
├── .gitignore
├── README.md
├── backend/
│   ├── requirements.txt
│   ├── .env.example            # copy to .env
│   ├── pytest.ini
│   ├── app/
│   │   ├── config.py           # all settings, read from .env
│   │   ├── exceptions.py       # typed errors -> HTTP status codes
│   │   ├── pdf_loader.py       # PDF -> text per page
│   │   ├── chunker.py          # page text -> overlapping chunks
│   │   ├── embeddings.py       # text -> vectors (OpenAI embeddings)
│   │   ├── vector_store.py     # ChromaDB wrapper
│   │   ├── retriever.py        # hybrid search: vector + BM25 + RRF
│   │   ├── reranker.py         # LLM reranking (OpenAI)
│   │   ├── prompts.py          # prompt templates
│   │   ├── llm.py              # OpenAI client + mock client
│   │   ├── cache.py            # exact + semantic answer cache
│   │   ├── database.py         # PostgreSQL conversation storage
│   │   ├── rag_pipeline.py     # wires everything together
│   │   ├── schemas.py          # API request/response models
│   │   └── main.py             # FastAPI routes
│   └── tests/                  # pytest suite (no network needed)
└── frontend/
    ├── package.json
    ├── .env.example
    ├── index.html
    └── src/
        ├── main.jsx
        ├── App.jsx             # app state
        ├── api.js              # all backend calls
        ├── styles.css
        └── components/
            ├── Sidebar.jsx     # upload, document filter, chat history
            ├── ChatWindow.jsx  # message list + input box
            └── Message.jsx     # answer, citations, sources
```

---

## 2. Local setup

### Prerequisites
- Python **3.11**
- Node.js **18+**
- Docker (for PostgreSQL), or an existing PostgreSQL server
- An OpenAI API key

### Step 1: Start PostgreSQL
```bash
docker compose up -d
```
This starts Postgres on `localhost:5432` (user/password/db: `rag`/`rag`/`rag_chatbot`). The app creates its tables on first start.

### Step 2: Backend
> **Python 3.10+ is required (3.11 recommended).** Check with `python --version` first.
> If plain `python` is an older version (Anaconda often ships 3.8), pip fails with errors like
> `No matching distribution found for jiter>=0.10.0`. Create the venv with a 3.11 interpreter
> explicitly, e.g. `py -3.11 -m venv .venv` or `uv venv --python 3.11 .venv`.

```bash
cd backend
python3.11 -m venv .venv          # or: uv venv --python 3.11 .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
python --version                  # must print 3.10 or higher
pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env          # Windows: copy .env.example .env
# open .env and set OPENAI_API_KEY=sk-...

uvicorn app.main:app --reload --port 8000
```
There are no local models to download: embeddings and reranking are OpenAI API calls, so the backend starts in a few seconds.
API docs are at http://localhost:8000/docs.

### Step 3: Frontend
```bash
cd frontend
npm install
cp .env.example .env          # optional; defaults to http://localhost:8000
npm run dev
```
Open http://localhost:5173, upload a PDF, and start asking questions.

### Step 4: Run the tests
```bash
cd backend
pytest
```
The tests need no OpenAI key and no Postgres. They use a mock LLM, fake OpenAI clients, SQLite in memory, an in-memory ChromaDB and a fake embedder.

### Offline / no-key mode
Set `LLM_PROVIDER=mock` in `backend/.env`. Answers become echoes of the top source (prefixed with `[MOCK]`), which is enough to test the UI and pipeline without spending money. Set it back to `openai` for real answers.

---

## 3. How it works (for beginners)

RAG = **R**etrieve relevant passages from your documents, then have the LLM **G**enerate an answer using only those passages. The LLM never "memorises" your PDF. You give it the right pages at question time.

```
UPLOAD:  PDF ─► extract text per page ─► split into chunks ─► embed ─► store in ChromaDB

ASK:     question
           │
           ├─(1) rewrite follow-up into a standalone question   (uses chat history)
           ├─(2) cache lookup ── hit? ──► return cached answer   (no LLM call!)
           ├─(3) hybrid retrieval: vector search + BM25 ─► RRF fusion  (~20-40 candidates)
           ├─(4) LLM rerank (OpenAI scores 0-10) ─► keep best 5
           ├─(5) relevance guardrail ─► nothing relevant? say "not found"
           ├─(6) OpenAI answers using only those 5 chunks, citing [S1], [S2]…
           └─(7) save answer to cache + PostgreSQL
```

### Component by component

**`pdf_loader.py`: extraction.** PyMuPDF reads each page's text. We keep the **page number** with the text, which is what makes page citations possible. It also cleans whitespace, joins words hyphenated across line breaks, and raises clear errors for non-PDFs, corrupt or password-protected files, and scanned PDFs with no text.

**`chunker.py`: chunking.** Whole pages are too long to embed well and too long to send to the LLM. We split each page into chunks of about 800 characters. The splitter tries paragraph breaks first, then lines, then sentences, then words, so chunks stay readable. Neighbouring chunks **overlap** by 150 characters so a sentence cut at a boundary can still be found. Chunks never cross pages, so each one cites exactly one page.

**`embeddings.py`: embeddings.** OpenAI's `text-embedding-3-small` turns any text into 1,536 numbers. Texts with similar meaning get similar vectors. It runs on OpenAI's servers, so there's no local model, no PyTorch, and the backend stays small. Ingestion sends chunks in batches (`EMBEDDING_BATCH_SIZE`). Each embedding model gets its own Chroma collection (`pdf_chunks__<model>`), because vectors from different models can't be mixed: after switching models, re-upload your PDFs. In mock mode, an offline hash embedder is used instead. Vectors are normalised, so the dot product equals cosine similarity.

**`vector_store.py`: ChromaDB.** Stores each chunk's text, vector and metadata (file name, page, doc id) on disk in `backend/data/chroma`. A search returns the chunks whose vectors are closest to the question's vector. The document id is a hash of the file contents, so uploading the same PDF twice doesn't duplicate it.

**`retriever.py`: hybrid search (advanced).** Vector search understands meaning but can miss exact terms like `ISO-27001`, names or error codes. **BM25** keyword search catches exact terms but misses paraphrases. We run both and merge the two rankings with **Reciprocal Rank Fusion**: `score = Σ 1/(60 + rank)`. A chunk ranked high by both methods wins.

**`reranker.py`: reranking (advanced).** Retrieval embeds the question and the chunks *separately*, which is fast but rough. The **LLM reranker** ("LLM-as-a-judge") sends the question plus the top `RERANK_CANDIDATES` chunks (each labelled with its file name) to `gpt-4o-mini` in **one** JSON-mode call, gets a 0-10 relevance score per chunk, and keeps the best `RERANK_TOP_N`. This is the standard "retrieve wide (cheap), rerank narrow (smart)" pattern. If the call fails, it falls back to the retrieval order instead of failing the request.

**Relevance guardrail (advanced).** If even the best reranked chunk scores below `MIN_RELEVANCE_SCORE`, we reply "I couldn't find that in the uploaded documents" and **skip the LLM**. This reduces hallucinations and saves money.

**`prompts.py` + `llm.py`: generation.** Chunks are labelled `[S1]…[S5]` with file and page, and the system prompt tells the model to use only these excerpts and cite them. The API returns the full source list (file, page, text, score), so the UI can show exactly where each claim came from. `llm.py` has two clients with the same `chat()` method: `OpenAIClient` (real) and `MockLLMClient` (offline). OpenAI auth, quota and API errors become readable messages.

**Query rewriting (advanced).** "What is photosynthesis?" followed by "Where does **it** happen?" won't search well, because "it" means nothing to a vector DB. The last few turns are sent to the LLM to rewrite the follow-up into "Where does photosynthesis happen?" before retrieval. The UI shows the rewritten query with a ↻ icon.

**`cache.py`: answer cache.**
- **Exact cache:** "What is RAG?" and "what is rag" normalise to the same key, so the second one is an instant hit.
- **Semantic cache:** "Explain RAG" vs "What is RAG?" have different text but almost the same meaning. If the embedding cosine similarity is at least `SEMANTIC_CACHE_THRESHOLD` (0.95), the cached answer is reused.
- A **new question** misses the cache and goes through the full pipeline to the LLM.
- Entries expire after `CACHE_TTL_SECONDS`, the least recently used are evicted when full, and the whole cache is **cleared when documents are added or removed**, because old answers might be outdated.
- The cache is checked *after* query rewriting, so a follow-up that resolves to an already-answered question also hits.
- The UI marks cached answers with a green "cached (exact/semantic)" badge.

**`database.py`: PostgreSQL conversation storage.** Two tables: `conversations` and `messages`. Every question and answer is stored, including its sources and whether it came from the cache. This powers the chat history sidebar and the query rewriting. It uses SQLAlchemy, so the tests can swap in SQLite.

**`main.py`: API + error handling.** Every expected error is a typed exception (`InvalidPDFError` → 400, `NoDocumentsError` → 400, `NotFoundError` → 404, `LLMError` → 502), returned as `{"detail": "..."}`. Unexpected errors are logged and return a generic 500 without leaking internals. Uploads are checked for extension, size and emptiness.

### Pipeline view (connected to the chat)
Every chat question goes through `POST /api/chat/stream`, so its pipeline is traced live:
- **Chat page:** a side panel (toggle with "🔍 Show pipeline") animates the steps while the answer is generated. Each answer has a "🔍 Pipeline" button that reopens its trace.
- **Pipeline Inspector page (`#/pipeline`):** a full-screen view of the same traces. It has a stage bar, stat cards, a retrieval funnel, a timing chart, and expandable step details. Pick any earlier question from the dropdown. Questions asked here go into the same chat conversation.
- Traces are kept in browser memory for the current session. Reloading the page clears them, but chat history stays in PostgreSQL.

### Pipeline Inspector details
The full view shows all 12 steps: load history → rewrite → embed → cache → vector search → BM25 → RRF fusion → rerank → guardrail → build prompt → LLM → save. Each card shows the step's duration, a beginner explanation, and **Details**:
- The hits tables show the scores at each stage. Compare the vector, BM25, RRF and rerank columns to see how the ranking changes.
- You can read the exact system and user prompt sent to the LLM.
- On a cache hit, you'll see the retrieval and LLM steps marked as skipped.
- A timing chart at the bottom shows where the time went.

"Slow motion" pauses briefly after each step so you can follow it. Follow-up questions on this page share one session, so you can watch query rewriting resolve "her" or "his". Click "New session" to start over.

How it works: `RAGPipeline.ask(..., on_event=...)` reports each step through a small `Tracer`, and `POST /api/chat/stream` sends those events to the browser as Server-Sent Events while the pipeline runs in a worker thread. The normal `/api/chat` path passes no callback, so it pays no extra cost.

### API endpoints
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | status, active LLM, chunk count |
| POST | `/api/documents` | upload + index a PDF (multipart `file`) |
| GET | `/api/documents` | list indexed PDFs |
| DELETE | `/api/documents/{doc_id}` | remove a PDF |
| POST | `/api/chat` | `{question, conversation_id?, doc_ids?}` → answer + sources |
| POST | `/api/chat/stream` | same body; streams one SSE event per pipeline step, then the result |
| GET | `/api/conversations` | list chats |
| GET | `/api/conversations/{id}/messages` | chat history |
| DELETE | `/api/conversations/{id}` | delete a chat |
| GET / DELETE | `/api/cache/stats`, `/api/cache` | inspect / clear cache |

---

## 4. Configuration (`backend/.env`)

| Variable | Default | What it does |
|---|---|---|
| `LLM_PROVIDER` | `openai` | `openai` or `mock` |
| `OPENAI_API_KEY` | – | required for `openai` |
| `OPENAI_MODEL` | `gpt-4o-mini` | any chat model |
| `DATABASE_URL` | local docker Postgres | SQLAlchemy URL |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | 800 / 150 | characters |
| `RETRIEVAL_TOP_K` | 20 | candidates per retriever |
| `RERANK_TOP_N` | 5 | chunks sent to the LLM |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | OpenAI embedding model |
| `RERANKER_ENABLED` | true | turn the LLM reranker off (saves one API call per question) |
| `RERANKER_MODEL` | `gpt-4o-mini` | model that scores the candidates |
| `RERANK_CANDIDATES` | 15 | how many fused candidates the reranker reads |
| `MIN_RELEVANCE_SCORE` | off | optional guardrail on the 0-10 rerank score (e.g. 2) |
| `HISTORY_TURNS` | 4 | Q/A pairs used for query rewriting |
| `CACHE_ENABLED` | true | answer cache on/off |
| `SEMANTIC_CACHE_THRESHOLD` | 0.95 | lower = more aggressive reuse |
| `CACHE_TTL_SECONDS` | 3600 | cache lifetime |

> If you change `CHUNK_SIZE` or the embedding model, delete `backend/data/chroma` and re-upload your PDFs.

---

## 5. Troubleshooting
- **`OPENAI_API_KEY is empty`**: set the key in `backend/.env`, or use `LLM_PROVIDER=mock`.
- **`connection refused` on port 5432**: Postgres isn't running. Run `docker compose up -d`.
- **"No extractable text found"**: the PDF is a scanned image. Run OCR on it first.
- **Frontend says "Cannot reach the backend"**: start uvicorn on port 8000, or set `VITE_API_URL` in `frontend/.env`.
- **CORS errors**: add your frontend URL to `CORS_ORIGINS`.

## 6. Ideas for next steps
Streaming responses (SSE), Redis for a shared cache, Alembic migrations, OCR for scanned PDFs, a RAG evaluation set (RAGAS), and auth with per-user documents.
