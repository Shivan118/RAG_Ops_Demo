import { useRef, useState } from "react";

export default function Sidebar({
  page, documents, selectedDocs, onToggleDoc, onUpload, onDeleteDocument,
  conversations, activeConversation, onOpenConversation, onDeleteConversation, onNewChat,
}) {
  const inputRef = useRef(null);
  const [status, setStatus] = useState(null); // {type: "info"|"error"|"ok", text}

  async function handleFile(file) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setStatus({ type: "error", text: "Please choose a .pdf file." });
      return;
    }
    setStatus({ type: "info", text: `Indexing ${file.name}…` });
    try {
      const doc = await onUpload(file);
      const verb = doc.status === "already_indexed" ? "Already indexed" : "Indexed";
      setStatus({ type: "ok", text: `${verb}: ${doc.pages} pages, ${doc.chunks} chunks` });
    } catch (e) {
      setStatus({ type: "error", text: e.message });
    } finally {
      inputRef.current.value = "";
    }
  }

  return (
    <aside className="sidebar">
      <h1 className="brand">PDF RAG Chatbot</h1>
      <nav className="nav">
        <a href="#/" className={page === "chat" ? "active" : ""}>💬 Chat</a>
        <a href="#/pipeline" className={page === "pipeline" ? "active" : ""}>🔍 Pipeline Inspector</a>
      </nav>

      <section>
        <h2>Documents</h2>
        <div
          className="dropzone"
          onClick={() => inputRef.current.click()}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            handleFile(e.dataTransfer.files[0]);
          }}
        >
          Drop a PDF here or <u>browse</u>
          <input
            ref={inputRef}
            type="file"
            accept="application/pdf"
            hidden
            onChange={(e) => handleFile(e.target.files[0])}
          />
        </div>
        {status && <p className={`status ${status.type}`}>{status.text}</p>}

        {documents.length > 0 && (
          <p className="hint">
            {selectedDocs.length ? "Searching selected PDFs only" : "Searching all PDFs (tick to filter)"}
          </p>
        )}
        <ul className="list">
          {documents.map((d) => (
            <li key={d.doc_id}>
              <label title={d.filename}>
                <input
                  type="checkbox"
                  checked={selectedDocs.includes(d.doc_id)}
                  onChange={() => onToggleDoc(d.doc_id)}
                />
                <span className="truncate">{d.filename}</span>
              </label>
              <span className="meta">{d.pages}p</span>
              <button className="icon" title="Remove" onClick={() => onDeleteDocument(d.doc_id)}>
                ✕
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section className="grow">
        <div className="row">
          <h2>Chats</h2>
          <button className="small" onClick={onNewChat}>+ New</button>
        </div>
        <ul className="list">
          {conversations.map((c) => (
            <li key={c.id} className={c.id === activeConversation ? "active" : ""}>
              <button className="link truncate" onClick={() => onOpenConversation(c.id)} title={c.title}>
                {c.title}
              </button>
              <button className="icon" title="Delete chat" onClick={() => onDeleteConversation(c.id)}>
                ✕
              </button>
            </li>
          ))}
        </ul>
      </section>
    </aside>
  );
}
