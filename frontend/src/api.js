// All calls to the FastAPI backend live here, so components stay simple.
// Unset (local dev) -> talk to uvicorn on :8000.
// Empty string (Docker/Kubernetes build) -> same origin; nginx proxies /api to the backend.
const API_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

async function request(path, options = {}) {
  let res;
  try {
    res = await fetch(`${API_URL}${path}`, options);
  } catch {
    throw new Error("Cannot reach the backend. Is it running on " + API_URL + "?");
  }
  if (res.status === 204) return null;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    // FastAPI puts error messages in `detail` (string, or a list for validation errors)
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join(", ") : body.detail;
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return body;
}

const json = (method, data) => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});

export const api = {
  health: () => request("/api/health"),
  listDocuments: () => request("/api/documents"),
  uploadDocument: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("/api/documents", { method: "POST", body: form });
  },
  deleteDocument: (docId) => request(`/api/documents/${docId}`, { method: "DELETE" }),
  ask: (question, conversationId, docIds) =>
    request("/api/chat", json("POST", { question, conversation_id: conversationId, doc_ids: docIds })),
  // Streams pipeline events (Server-Sent Events). `onEvent` is awaited for each one,
  // which lets the Pipeline page slow the animation down.
  askStream: async (question, conversationId, docIds, onEvent) => {
    let res;
    try {
      res = await fetch(`${API_URL}/api/chat/stream`, {
        ...json("POST", { question, conversation_id: conversationId, doc_ids: docIds }),
      });
    } catch {
      throw new Error("Cannot reach the backend. Is it running on " + API_URL + "?");
    }
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || `Request failed (${res.status})`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sep;
      while ((sep = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        if (block.startsWith("data: ")) await onEvent(JSON.parse(block.slice(6)));
      }
    }
  },
  listConversations: () => request("/api/conversations"),
  getMessages: (id) => request(`/api/conversations/${id}/messages`),
  deleteConversation: (id) => request(`/api/conversations/${id}`, { method: "DELETE" }),
};
