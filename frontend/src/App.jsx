import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { emptySteps } from "./pipelineSteps.js";
import Sidebar from "./components/Sidebar.jsx";
import ChatWindow from "./components/ChatWindow.jsx";
import PipelinePage from "./components/PipelinePage.jsx";
import PipelinePanel from "./components/PipelinePanel.jsx";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// localStorage can be unavailable (private mode, blocked storage), so never let it throw.
const LAST_CHAT_KEY = "rag.activeConversationId";
const storage = {
  get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } },
  remove: (k) => { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};

// Tiny hash router: "#/pipeline" shows the Pipeline Inspector, anything else the chat.
const currentPage = () => (window.location.hash === "#/pipeline" ? "pipeline" : "chat");

// App owns the shared state; child components receive data + callbacks as props.
export default function App() {
  const [page, setPage] = useState(currentPage);
  useEffect(() => {
    const onHash = () => setPage(currentPage());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash); // cleanup must be a function
  }, []);

  const [documents, setDocuments] = useState([]);
  const [selectedDocs, setSelectedDocs] = useState([]); // empty = search all PDFs
  const [conversations, setConversations] = useState([]);
  const [conversationId, setConversationId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [llmName, setLlmName] = useState("");

  // Pipeline traces: one "run" per question, shared by the Chat panel and the Pipeline page.
  const [runs, setRuns] = useState([]);
  const [activeRunId, setActiveRunId] = useState(null);
  const [panelOpen, setPanelOpen] = useState(true);
  const [slowMo, setSlowMo] = useState(true);
  const slowMoRef = useRef(slowMo); // read inside the streaming loop, so toggling applies mid-run
  slowMoRef.current = slowMo;
  const activeRun = runs.find((r) => r.id === activeRunId) || null;
  const updateRun = (id, fn) => setRuns((rs) => rs.map((r) => (r.id === id ? fn(r) : r)));

  const refreshDocuments = () => api.listDocuments().then(setDocuments);
  const refreshConversations = () => api.listConversations().then(setConversations);
  const report = (e) => setError(e.message);

  // Remember the open chat across page reloads, so a refresh doesn't start a new conversation.
  const [chatToRestore] = useState(() => storage.get(LAST_CHAT_KEY));

  useEffect(() => {
    api.health().then((h) => setLlmName(h.llm)).catch(report);
    refreshDocuments().catch(() => {});
    refreshConversations().catch(() => {});
    if (chatToRestore) {
      api.getMessages(chatToRestore)
        .then((msgs) => {
          setConversationId(chatToRestore);
          setMessages(msgs);
        })
        .catch(() => storage.remove(LAST_CHAT_KEY)); // chat was deleted: start fresh
    }
  }, []);

  useEffect(() => {
    if (conversationId) storage.set(LAST_CHAT_KEY, conversationId);
  }, [conversationId]);

  async function handleUpload(file) {
    setError("");
    const doc = await api.uploadDocument(file); // errors are shown by the upload panel
    await refreshDocuments();
    return doc;
  }

  async function handleDeleteDocument(docId) {
    try {
      await api.deleteDocument(docId);
      setSelectedDocs((s) => s.filter((id) => id !== docId));
      await refreshDocuments();
    } catch (e) {
      report(e);
    }
  }

  async function openConversation(id) {
    setError("");
    try {
      const msgs = await api.getMessages(id);
      setConversationId(id);
      setMessages(msgs);
    } catch (e) {
      report(e);
    }
  }

  async function handleDeleteConversation(id) {
    try {
      await api.deleteConversation(id);
      if (id === conversationId) newChat();
      await refreshConversations();
    } catch (e) {
      report(e);
    }
  }

  function newChat() {
    storage.remove(LAST_CHAT_KEY);
    setConversationId(null);
    setMessages([]);
    setError("");
  }

  // Ask through the streaming endpoint so every step is traced live.
  async function handleAsk(question) {
    const runId = `${Date.now()}`;
    setError("");
    setBusy(true);
    setRuns((rs) => [...rs, { id: runId, question, steps: emptySteps(), result: null, error: "", running: true }]);
    setActiveRunId(runId);
    setMessages((m) => [...m, { role: "user", content: question }]); // optimistic update
    let finished = false;
    try {
      await api.askStream(question, conversationId, selectedDocs.length ? selectedDocs : null, async (ev) => {
        if (ev.type === "step") {
          updateRun(runId, (r) => ({ ...r, steps: { ...r.steps, [ev.id]: { ...r.steps[ev.id], ...ev } } }));
          if (slowMoRef.current && ev.status !== "running") await sleep(250); // let each step be seen
        } else if (ev.type === "result") {
          finished = true;
          const res = ev.result;
          updateRun(runId, (r) => ({ ...r, result: res }));
          setConversationId(res.conversation_id);
          setMessages((m) => [
            ...m,
            {
              role: "assistant", content: res.answer, sources: res.sources, cache_hit: res.cache_hit,
              rewritten_query: res.rewritten_query, latency_ms: res.latency_ms, runId,
            },
          ]);
        } else if (ev.type === "error") {
          throw new Error(ev.detail);
        }
      });
      if (!finished) throw new Error("The response ended unexpectedly. Check the backend logs.");
      refreshConversations();
    } catch (e) {
      updateRun(runId, (r) => ({ ...r, error: e.message }));
      setMessages((m) => [...m, { role: "error", content: e.message }]);
    } finally {
      updateRun(runId, (r) => ({ ...r, running: false }));
      setBusy(false);
    }
  }

  function viewPipeline(runId) {
    setActiveRunId(runId);
    setPanelOpen(true);
  }

  return (
    <div className="app">
      {page !== "pipeline" && (
      <Sidebar
        page={page}
        documents={documents}
        selectedDocs={selectedDocs}
        onToggleDoc={(id) =>
          setSelectedDocs((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))
        }
        onUpload={handleUpload}
        onDeleteDocument={handleDeleteDocument}
        conversations={conversations}
        activeConversation={conversationId}
        onOpenConversation={openConversation}
        onDeleteConversation={handleDeleteConversation}
        onNewChat={newChat}
      />
      )}
      {page === "pipeline" ? (
        <PipelinePage
          activeRun={activeRun}
          onAsk={handleAsk}
          busy={busy}
          hasDocuments={documents.length > 0}
          slowMo={slowMo}
          onToggleSlowMo={() => setSlowMo((v) => !v)}
          llmName={llmName}
          docCount={documents.length}
          chunkCount={documents.reduce((t, d) => t + d.chunks, 0)}
        />
      ) : (
        <>
          <ChatWindow
            messages={messages}
            busy={busy}
            error={error}
            llmName={llmName}
            hasDocuments={documents.length > 0}
            onAsk={handleAsk}
            onViewPipeline={viewPipeline}
            panelOpen={panelOpen}
            onTogglePanel={() => setPanelOpen((v) => !v)}
          />
          {panelOpen && (
            <PipelinePanel
              run={activeRun}
              slowMo={slowMo}
              onToggleSlowMo={() => setSlowMo((v) => !v)}
              onClose={() => setPanelOpen(false)}
            />
          )}
        </>
      )}
    </div>
  );
}
