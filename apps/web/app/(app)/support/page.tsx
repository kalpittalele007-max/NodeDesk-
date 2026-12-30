"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  apiFetch,
  getApiUrl,
  getToken,
  type Conversation,
  type ConversationDetail,
  type KnowledgeDocument,
  type TestQueryResult,
} from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

export default function SupportPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [docs, setDocs] = useState<KnowledgeDocument[] | null>(null);
  const [docTitle, setDocTitle] = useState("");
  const [docText, setDocText] = useState("");
  const [question, setQuestion] = useState("");
  const [testResult, setTestResult] = useState<TestQueryResult | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const [conversations, setConversations] = useState<Conversation[] | null>(null);
  const [active, setActive] = useState<ConversationDetail | null>(null);
  const [newMessage, setNewMessage] = useState("");
  const [replyText, setReplyText] = useState("");

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const loadKnowledge = useCallback(async (id: string) => {
    try {
      setDocs(await apiFetch<KnowledgeDocument[]>(`/workspaces/${id}/knowledge/documents`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load knowledge documents");
    }
  }, []);

  const loadConversations = useCallback(async (id: string) => {
    try {
      setConversations(await apiFetch<Conversation[]>(`/workspaces/${id}/support/conversations`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load conversations");
    }
  }, []);

  useEffect(() => {
    if (wsId) {
      loadKnowledge(wsId);
      loadConversations(wsId);
    }
  }, [wsId, loadKnowledge, loadConversations]);

  async function addTextDocument() {
    if (!docTitle.trim() || !docText.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/workspaces/${wsId}/knowledge/documents`, {
        method: "POST",
        body: JSON.stringify({ title: docTitle.trim(), text: docText }),
      });
      setDocTitle("");
      setDocText("");
      await loadKnowledge(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add the document");
    } finally {
      setBusy(false);
    }
  }

  async function uploadDocument() {
    const file = fileRef.current?.files?.[0];
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const body = new FormData();
      body.append("file", file);
      const token = getToken();
      const res = await fetch(`${getApiUrl()}/workspaces/${wsId}/knowledge/documents/upload`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        body,
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => ({ detail: "Upload failed" }));
        throw new Error(detail.detail ?? "Upload failed");
      }
      if (fileRef.current) fileRef.current.value = "";
      await loadKnowledge(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setBusy(false);
    }
  }

  async function deleteDocument(id: string) {
    setError(null);
    try {
      await apiFetch(`/knowledge/documents/${id}`, { method: "DELETE" });
      await loadKnowledge(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete the document");
    }
  }

  async function runTest() {
    if (!question.trim()) return;
    setBusy(true);
    setError(null);
    setTestResult(null);
    try {
      setTestResult(
        await apiFetch<TestQueryResult>(`/workspaces/${wsId}/knowledge/test-query`, {
          method: "POST",
          body: JSON.stringify({ question: question.trim() }),
        }),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Test query failed");
    } finally {
      setBusy(false);
    }
  }

  async function startConversation() {
    if (!newMessage.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const detail = await apiFetch<ConversationDetail>(`/workspaces/${wsId}/support/conversations`, {
        method: "POST",
        body: JSON.stringify({ channel: "widget", message: newMessage.trim() }),
      });
      setNewMessage("");
      setActive(detail);
      await loadConversations(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the conversation");
    } finally {
      setBusy(false);
    }
  }

  const openConversation = useCallback(async (id: string) => {
    setError(null);
    try {
      setActive(await apiFetch<ConversationDetail>(`/support/conversations/${id}`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open the conversation");
    }
  }, []);

  async function sendMessage() {
    if (!active || !replyText.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/support/conversations/${active.id}/messages`, {
        method: "POST",
        body: JSON.stringify({ message: replyText.trim() }),
      });
      setReplyText("");
      await openConversation(active.id);
      await loadConversations(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not send the message");
    } finally {
      setBusy(false);
    }
  }

  async function act(path: "takeover" | "resolve") {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/support/conversations/${active.id}/${path}`, { method: "POST" });
      await openConversation(active.id);
      await loadConversations(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  async function sendHumanReply() {
    if (!active || !replyText.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/support/conversations/${active.id}/reply`, {
        method: "POST",
        body: JSON.stringify({ message: replyText.trim() }),
      });
      setReplyText("");
      await openConversation(active.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not send the reply");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Support &amp; Knowledge Base</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Answers come only from the workspace&apos;s approved knowledge, with citations. Unsupported or sensitive
            requests escalate to a person.
          </p>
        </div>
        <WorkspaceSelect workspaces={workspaces} value={wsId} onChange={setWsId} />
      </div>

      {error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Knowledge base</h2>

        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end", marginBottom: 14 }}>
          <div className="field" style={{ flex: "1 1 220px" }}>
            <label htmlFor="kbTitle">Document title</label>
            <input id="kbTitle" value={docTitle} onChange={(e) => setDocTitle(e.target.value)} placeholder="Refund policy" />
          </div>
          <div className="field" style={{ flex: "2 1 320px" }}>
            <label htmlFor="kbText">Text</label>
            <input id="kbText" value={docText} onChange={(e) => setDocText(e.target.value)} placeholder="Paste an FAQ or policy…" />
          </div>
          <button className="btn btn-primary" onClick={addTextDocument} disabled={busy || !wsId}>
            Add text
          </button>
        </div>

        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", marginBottom: 14 }}>
          <input ref={fileRef} type="file" accept="application/pdf,.txt,.md,.csv" />
          <button className="btn" onClick={uploadDocument} disabled={busy || !wsId}>
            Upload PDF / text file
          </button>
        </div>

        {docs === null ? (
          <div className="skeleton" />
        ) : docs.length === 0 ? (
          <div className="empty">
            <h3>No knowledge yet</h3>
            <p>Add an FAQ, a policy or a PDF — the support agent can only answer from what is here.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Document</th>
                <th>Type</th>
                <th>Chunks</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.id}>
                  <td>{d.title}</td>
                  <td className="secondary">{d.content_type}</td>
                  <td>{d.chunk_count}</td>
                  <td>
                    <span className={d.status === "ready" ? "badge badge-ok" : "badge badge-warn"}>{d.status}</span>
                  </td>
                  <td>
                    <button className="btn" onClick={() => deleteDocument(d.id)}>
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 4px", fontSize: 17 }}>Test a question</h2>
        <p className="muted" style={{ margin: "0 0 12px", fontSize: 13 }}>
          Ask before activating the agent: see the answer, its citations and the chunks retrieved.
        </p>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <div className="field" style={{ flex: "1 1 320px" }}>
            <label htmlFor="kbQuestion">Question</label>
            <input
              id="kbQuestion"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="What is your refund policy?"
            />
          </div>
          <button className="btn btn-primary" onClick={runTest} disabled={busy || !wsId} style={{ alignSelf: "flex-end" }}>
            {busy ? "Checking…" : "Ask"}
          </button>
        </div>

        {testResult ? (
          <div style={{ marginTop: 16 }}>
            <div className="card" style={{ background: "var(--bg)" }}>
              <div style={{ display: "flex", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                <span className={testResult.supported ? "badge badge-ok" : "badge badge-warn"}>
                  {testResult.supported ? "supported" : "not supported"}
                </span>
                {testResult.escalate ? <span className="badge badge-error">escalate</span> : null}
                <span className="badge">{testResult.category}</span>
                <span className="badge">confidence {testResult.confidence.toFixed(2)}</span>
              </div>
              <p style={{ margin: 0 }}>{testResult.answer}</p>
              {testResult.escalation_reason ? (
                <p className="muted" style={{ margin: "8px 0 0", fontSize: 13 }}>
                  Escalation reason: {testResult.escalation_reason}
                </p>
              ) : null}
              {testResult.citations.length > 0 ? (
                <div style={{ marginTop: 10 }}>
                  <strong style={{ fontSize: 13 }}>Citations</strong>
                  <ul style={{ margin: "6px 0 0", paddingLeft: 18, fontSize: 13 }}>
                    {testResult.citations.map((c) => (
                      <li key={c.chunk_id}>
                        {c.document_title} · chunk {c.chunk_id}
                        {c.quote ? ` — “${c.quote}”` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>

            <h3 style={{ margin: "14px 0 8px", fontSize: 14 }}>Retrieved chunks ({testResult.retrieved.length})</h3>
            <table className="table">
              <thead>
                <tr>
                  <th>Chunk</th>
                  <th>Document</th>
                  <th>Score</th>
                  <th>Ranks</th>
                </tr>
              </thead>
              <tbody>
                {testResult.retrieved.map((r) => (
                  <tr key={r.chunk_id}>
                    <td className="secondary" style={{ fontSize: 12 }}>{r.content.slice(0, 120)}…</td>
                    <td>{r.document_title}</td>
                    <td>{r.score}</td>
                    <td className="secondary" style={{ fontSize: 12 }}>
                      kw {r.keyword_rank ?? "—"} · vec {r.vector_rank ?? "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      <div className="card">
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Support conversations</h2>

        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
          <div className="field" style={{ flex: "1 1 320px" }}>
            <label htmlFor="newMessage">Start a conversation with a customer message</label>
            <input
              id="newMessage"
              value={newMessage}
              onChange={(e) => setNewMessage(e.target.value)}
              placeholder="What is the refund policy?"
            />
          </div>
          <button className="btn btn-primary" onClick={startConversation} disabled={busy || !wsId} style={{ alignSelf: "flex-end" }}>
            Start
          </button>
        </div>

        {conversations === null ? (
          <div className="skeleton" />
        ) : conversations.length === 0 ? (
          <div className="empty">
            <h3>No conversations yet</h3>
            <p>Start one above to try the support agent end to end.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Conversation</th>
                <th>Channel</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {conversations.map((c) => (
                <tr
                  key={c.id}
                  onClick={() => openConversation(c.id)}
                  style={{ cursor: "pointer", fontWeight: active?.id === c.id ? 600 : 400 }}
                >
                  <td>{c.subject ?? c.customer_ref ?? c.id.slice(0, 8)}</td>
                  <td className="secondary">{c.channel}</td>
                  <td>
                    <span
                      className={
                        c.status === "resolved"
                          ? "badge badge-ok"
                          : c.status === "escalated"
                            ? "badge badge-error"
                            : c.status === "human"
                              ? "badge badge-warn"
                              : "badge"
                      }
                    >
                      {c.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {active ? (
          <div style={{ marginTop: 20 }}>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
              <h3 style={{ margin: 0, fontSize: 15 }}>Conversation · {active.status}</h3>
              <div style={{ display: "flex", gap: 8 }}>
                <button className="btn" onClick={() => act("takeover")} disabled={busy}>
                  Take over
                </button>
                <button className="btn" onClick={() => act("resolve")} disabled={busy}>
                  Resolve
                </button>
              </div>
            </div>

            <div style={{ display: "grid", gap: 10, margin: "12px 0" }}>
              {active.messages.map((m) => (
                <div key={m.id} className="card" style={{ padding: 12, background: m.role === "customer" ? "var(--bg)" : "var(--surface)" }}>
                  <div style={{ display: "flex", gap: 8, marginBottom: 4 }}>
                    <span className="badge">{m.role}</span>
                    {m.role === "assistant" ? (
                      <span className={m.grounded ? "badge badge-ok" : "badge badge-warn"}>
                        {m.grounded ? "grounded" : "ungrounded"}
                      </span>
                    ) : null}
                  </div>
                  <p style={{ margin: 0 }}>{m.content}</p>
                  {m.citations && m.citations.length > 0 ? (
                    <p className="muted" style={{ margin: "6px 0 0", fontSize: 12 }}>
                      Sources: {m.citations.map((c) => `${c.document_title} #${c.chunk_id}`).join(", ")}
                    </p>
                  ) : null}
                </div>
              ))}
            </div>

            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <div className="field" style={{ flex: "1 1 320px" }}>
                <label htmlFor="replyText">
                  {active.status === "human" ? "Reply as a human" : "Send another customer message"}
                </label>
                <input id="replyText" value={replyText} onChange={(e) => setReplyText(e.target.value)} />
              </div>
              <button
                className="btn btn-primary"
                onClick={active.status === "human" ? sendHumanReply : sendMessage}
                disabled={busy}
                style={{ alignSelf: "flex-end" }}
              >
                Send
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </>
  );
}
