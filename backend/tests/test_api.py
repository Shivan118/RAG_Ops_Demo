"""HTTP API tests using FastAPI's TestClient with an injected offline pipeline."""
import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(pipeline, settings):
    with TestClient(create_app(pipeline=pipeline, settings=settings)) as c:
        yield c


def _upload(client, data: bytes, name="bio.pdf"):
    return client.post("/api/documents", files={"file": (name, data, "application/pdf")})


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["llm"] == "mock"


def test_upload_list_delete(client, sample_pdf):
    res = _upload(client, sample_pdf)
    assert res.status_code == 200 and res.json()["pages"] == 2
    docs = client.get("/api/documents").json()
    assert len(docs) == 1 and docs[0]["filename"] == "bio.pdf"
    assert client.delete(f"/api/documents/{docs[0]['doc_id']}").status_code == 204
    assert client.get("/api/documents").json() == []


def test_upload_rejects_non_pdf(client):
    assert _upload(client, b"text", name="notes.txt").status_code == 400


def test_upload_rejects_broken_pdf(client):
    res = _upload(client, b"not really a pdf")
    assert res.status_code == 400 and "valid PDF" in res.json()["detail"]


def test_chat_before_upload_returns_400(client):
    res = client.post("/api/chat", json={"question": "hello?"})
    assert res.status_code == 400 and "Upload a PDF" in res.json()["detail"]


def test_chat_flow_and_history(client, sample_pdf):
    _upload(client, sample_pdf)
    res = client.post("/api/chat", json={"question": "What produces ATP?"})
    assert res.status_code == 200
    body = res.json()
    assert body["sources"] and body["sources"][0]["page"] == 2

    cid = body["conversation_id"]
    again = client.post("/api/chat", json={"question": "What produces ATP?"}).json()
    assert again["cache_hit"] == "exact"

    messages = client.get(f"/api/conversations/{cid}/messages").json()
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["sources"][0]["page"] == 2
    assert any(c["id"] == cid for c in client.get("/api/conversations").json())
    assert client.get("/api/cache/stats").json()["hits"] == 1


def test_chat_validation(client):
    assert client.post("/api/chat", json={"question": ""}).status_code == 422
    assert client.post("/api/chat", json={"question": "   "}).status_code == 400


def test_unknown_conversation_404(client):
    assert client.get("/api/conversations/nope/messages").status_code == 404
    assert client.delete("/api/conversations/nope").status_code == 404


def test_chat_stream_emits_steps_then_result(client, sample_pdf):
    import json

    _upload(client, sample_pdf)
    with client.stream("POST", "/api/chat/stream", json={"question": "What produces ATP?"}) as res:
        assert res.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[6:]) for line in res.iter_lines() if line.startswith("data: ")]
    assert events[0] == {"type": "step", "id": "history", "status": "running"}
    assert events[-1]["type"] == "result" and events[-1]["result"]["sources"]


def test_chat_stream_reports_errors_as_events(client):
    import json

    with client.stream("POST", "/api/chat/stream", json={"question": "hi"}) as res:
        events = [json.loads(line[6:]) for line in res.iter_lines() if line.startswith("data: ")]
    assert events == [{"type": "error", "detail": "No documents indexed yet. Upload a PDF first."}]


def test_liveness_and_readiness_probes(client):
    assert client.get("/api/health/live").json() == {"status": "alive"}
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200 and ready.json()["status"] == "ready"


def test_readiness_fails_when_database_is_down(client, pipeline):
    def broken_ping():
        raise ConnectionError("database unreachable")

    pipeline.conversations.ping = broken_ping
    res = client.get("/api/health/ready")
    assert res.status_code == 503 and "unreachable" in res.json()["detail"]
    assert client.get("/api/health/live").status_code == 200  # liveness unaffected
