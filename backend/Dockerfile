# syntax=docker/dockerfile:1.7
# ---------------------------------------------------------------------------
# RAG backend image (FastAPI + ChromaDB; embeddings & reranking via OpenAI API)
#
# Optimisations:
#   * multi-stage: build tools and pip caches never reach the final image
#   * no local ML models / PyTorch: embeddings and reranking are OpenAI API
#     calls, so the image is small and the container starts in seconds
#   * BuildKit cache mounts: re-builds reuse downloaded wheels
#   * dependency layer is cached separately from the app code
#   * runs as a non-root user (uid 10001)
# ---------------------------------------------------------------------------
ARG PYTHON_VERSION=3.11

# ============================ builder stage ================================
FROM python:${PYTHON_VERSION}-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH
RUN python -m venv /opt/venv

# Dependencies first (copied alone, so code changes don't invalidate this layer).
# pytest is a dev-only dependency and is left out of the image.
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    grep -vE '^\s*pytest' requirements.txt > requirements.prod.txt && \
    pip install -r requirements.prod.txt

# Trim files never used at runtime: the test suites some packages ship.
RUN find /opt/venv/lib/python3.11/site-packages -type d -name tests -prune -exec rm -rf {} +

# ============================ runtime stage ================================
FROM python:${PYTHON_VERSION}-slim AS runtime

LABEL org.opencontainers.image.title="rag-backend" \
      org.opencontainers.image.description="PDF RAG chatbot API (FastAPI)"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    ANONYMIZED_TELEMETRY=False

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app
WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=10001:10001 app ./app

# /app/data holds ChromaDB + uploaded PDFs (mount a volume here in Kubernetes).
RUN mkdir -p /app/data && chown 10001:10001 /app/data
USER 10001

EXPOSE 8000

# Used by plain `docker run`; Kubernetes uses its own probes instead.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/live', timeout=4)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "20"]
