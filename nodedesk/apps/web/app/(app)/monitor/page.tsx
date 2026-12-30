"use client";

import { useCallback, useEffect, useState } from "react";
import {
  apiFetch,
  type Alert,
  type MonitorChange,
  type MonitorSource,
  type ReviewReply,
} from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

function fmt(iso: string | null) {
  if (!iso) return "never";
  return new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

export default function MonitorPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [sources, setSources] = useState<MonitorSource[] | null>(null);
  const [changes, setChanges] = useState<MonitorChange[] | null>(null);
  const [alerts, setAlerts] = useState<Alert[] | null>(null);
  const [replies, setReplies] = useState<ReviewReply[] | null>(null);

  const [kind, setKind] = useState("review_page");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [interval, setInterval] = useState(1440);
  const [reviewText, setReviewText] = useState("");

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const loadAll = useCallback(async (id: string) => {
    try {
      const [s, c, a, r] = await Promise.all([
        apiFetch<MonitorSource[]>(`/workspaces/${id}/monitor/sources`),
        apiFetch<MonitorChange[]>(`/workspaces/${id}/monitor/changes`),
        apiFetch<Alert[]>(`/workspaces/${id}/alerts`),
        apiFetch<ReviewReply[]>(`/workspaces/${id}/review-replies`),
      ]);
      setSources(s);
      setChanges(c);
      setAlerts(a);
      setReplies(r);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the monitor data");
    }
  }, []);

  useEffect(() => {
    if (wsId) loadAll(wsId);
  }, [wsId, loadAll]);

  async function addSource() {
    if (!name.trim() || !url.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/workspaces/${wsId}/monitor/sources`, {
        method: "POST",
        body: JSON.stringify({ kind, name: name.trim(), url: url.trim(), interval_minutes: interval }),
      });
      setName("");
      setUrl("");
      await loadAll(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add the source");
    } finally {
      setBusy(false);
    }
  }

  async function runSource(id: string) {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/monitor/sources/${id}/run`, { method: "POST" });
      await loadAll(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not run the source");
    } finally {
      setBusy(false);
    }
  }

  async function runDue() {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/workspaces/${wsId}/monitor/run-due`, { method: "POST" });
      await loadAll(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not run due sources");
    } finally {
      setBusy(false);
    }
  }

  async function alertAction(id: string, action: "acknowledge" | "dismiss") {
    setError(null);
    try {
      await apiFetch(`/alerts/${id}/${action}`, { method: "POST" });
      await loadAll(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the alert");
    }
  }

  async function draftReply() {
    if (!reviewText.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/workspaces/${wsId}/review-replies`, {
        method: "POST",
        body: JSON.stringify({ review_text: reviewText.trim() }),
      });
      setReviewText("");
      await loadAll(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not draft the reply");
    } finally {
      setBusy(false);
    }
  }

  async function publishReply(id: string) {
    setError(null);
    try {
      await apiFetch(`/review-replies/${id}/publish`, { method: "POST" });
      await loadAll(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not publish the reply");
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Monitor &amp; Alerts</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Watch permitted public pages, detect meaningful changes, and reply to reviews only after approval.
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
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Watchlist</h2>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end", marginBottom: 14 }}>
          <div className="field">
            <label htmlFor="mKind">Kind</label>
            <select id="mKind" value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="review_page">Review page</option>
              <option value="competitor_page">Competitor page</option>
              <option value="feed">Feed</option>
              <option value="api">API</option>
            </select>
          </div>
          <div className="field" style={{ flex: "1 1 200px" }}>
            <label htmlFor="mName">Name</label>
            <input id="mName" value={name} onChange={(e) => setName(e.target.value)} placeholder="Google reviews" />
          </div>
          <div className="field" style={{ flex: "2 1 280px" }}>
            <label htmlFor="mUrl">URL</label>
            <input id="mUrl" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/reviews" />
          </div>
          <div className="field">
            <label htmlFor="mInterval">Every (min)</label>
            <input
              id="mInterval"
              type="number"
              min={5}
              value={interval}
              onChange={(e) => setInterval(Number(e.target.value))}
              style={{ width: 90 }}
            />
          </div>
          <button className="btn btn-primary" onClick={addSource} disabled={busy || !wsId}>
            Add source
          </button>
          <button className="btn" onClick={runDue} disabled={busy || !wsId}>
            Run due sources
          </button>
        </div>

        {sources === null ? (
          <div className="skeleton" />
        ) : sources.length === 0 ? (
          <div className="empty">
            <h3>No sources yet</h3>
            <p>Add a review page or a competitor page to watch.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Source</th>
                <th>Kind</th>
                <th>Last run</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {sources.map((s) => (
                <tr key={s.id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{s.name}</div>
                    <div className="muted" style={{ fontSize: 12 }}>{s.url}</div>
                  </td>
                  <td className="secondary">{s.kind}</td>
                  <td className="secondary">{fmt(s.last_run_at)}</td>
                  <td>
                    <span
                      className={
                        s.last_status === "ok"
                          ? "badge badge-ok"
                          : s.last_status === "changed"
                            ? "badge badge-warn"
                            : s.last_status === "error" || s.last_status === "blocked"
                              ? "badge badge-error"
                              : "badge"
                      }
                    >
                      {s.last_status}
                    </span>
                  </td>
                  <td>
                    <button className="btn" onClick={() => runSource(s.id)} disabled={busy}>
                      Run now
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Alerts</h2>
        {alerts === null ? (
          <div className="skeleton" />
        ) : alerts.length === 0 ? (
          <div className="empty">
            <h3>No alerts</h3>
            <p>An alert appears only when a change is judged meaningful.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Alert</th>
                <th>Severity</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {alerts.map((a) => (
                <tr key={a.id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{a.title}</div>
                    <div className="muted" style={{ fontSize: 12 }}>{a.body}</div>
                  </td>
                  <td>
                    <span className={a.severity === "high" || a.severity === "critical" ? "badge badge-error" : "badge badge-warn"}>
                      {a.severity}
                    </span>
                  </td>
                  <td>
                    <span className={a.status === "open" ? "badge badge-warn" : "badge"}>{a.status}</span>
                  </td>
                  <td>
                    {a.status === "open" ? (
                      <div style={{ display: "flex", gap: 6 }}>
                        <button className="btn" onClick={() => alertAction(a.id, "acknowledge")}>
                          Acknowledge
                        </button>
                        <button className="btn" onClick={() => alertAction(a.id, "dismiss")}>
                          Dismiss
                        </button>
                      </div>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Change history</h2>
        {changes === null ? (
          <div className="skeleton" />
        ) : changes.length === 0 ? (
          <div className="empty">
            <h3>No changes recorded</h3>
            <p>The first run of a source records a baseline snapshot.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Change</th>
                <th>Source</th>
                <th>Importance</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {changes.map((c) => (
                <tr key={c.id}>
                  <td>
                    <div>{c.summary}</div>
                    {c.details?.changes?.length ? (
                      <div className="muted" style={{ fontSize: 12 }}>{c.details.changes.join(" · ")}</div>
                    ) : null}
                  </td>
                  <td className="secondary">{c.source_name ?? "—"}</td>
                  <td>
                    <span className={c.meaningful ? "badge badge-warn" : "badge"}>{c.importance}</span>
                  </td>
                  <td className="secondary">{fmt(c.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card">
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Review replies</h2>
        <p className="muted" style={{ margin: "0 0 10px", fontSize: 13 }}>
          A draft goes to the Approval Queue; nothing is published until a person approves it.
        </p>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
          <div className="field" style={{ flex: "1 1 360px" }}>
            <label htmlFor="reviewText">Customer review</label>
            <input
              id="reviewText"
              value={reviewText}
              onChange={(e) => setReviewText(e.target.value)}
              placeholder="Paste the review text"
            />
          </div>
          <button className="btn btn-primary" onClick={draftReply} disabled={busy || !wsId} style={{ alignSelf: "flex-end" }}>
            Draft reply
          </button>
        </div>

        {replies === null ? (
          <div className="skeleton" />
        ) : replies.length === 0 ? (
          <div className="empty">
            <h3>No replies yet</h3>
            <p>Paste a review above to draft a reply.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Review</th>
                <th>Draft</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {replies.map((r) => (
                <tr key={r.id}>
                  <td style={{ maxWidth: 220 }}>{r.review_text.slice(0, 80)}…</td>
                  <td style={{ maxWidth: 320 }}>{r.draft_text}</td>
                  <td>
                    <span
                      className={
                        r.status === "published" || r.status === "approved"
                          ? "badge badge-ok"
                          : r.status === "rejected"
                            ? "badge badge-error"
                            : "badge badge-warn"
                      }
                    >
                      {r.status}
                    </span>
                  </td>
                  <td>
                    {r.status === "approved" ? (
                      <button className="btn" onClick={() => publishReply(r.id)}>
                        Publish
                      </button>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
