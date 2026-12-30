"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch, type Integration } from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

const PROVIDERS = ["openai", "anthropic", "whatsapp", "livekit", "s3", "google_drive", "razorpay", "stripe"];

export default function IntegrationsPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [items, setItems] = useState<Integration[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [provider, setProvider] = useState("openai");
  const [status, setStatus] = useState("configured");
  const [displayName, setDisplayName] = useState("");

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const load = useCallback(async (id: string) => {
    try {
      setItems(await apiFetch<Integration[]>(`/workspaces/${id}/integrations`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load integrations");
    }
  }, []);

  useEffect(() => {
    if (wsId) load(wsId);
  }, [wsId, load]);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/workspaces/${wsId}/integrations`, {
        method: "PUT",
        body: JSON.stringify({ provider, status, display_name: displayName || null, config: {} }),
      });
      setDisplayName("");
      await load(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the integration");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Integrations</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Connection status per workspace. Secrets are stored encrypted and never shown again.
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
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Record a connection</h2>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end" }}>
          <div className="field">
            <label htmlFor="iProvider">Provider</label>
            <select id="iProvider" value={provider} onChange={(e) => setProvider(e.target.value)}>
              {PROVIDERS.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="iStatus">Status</label>
            <select id="iStatus" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="not_connected">not_connected</option>
              <option value="configured">configured</option>
              <option value="connected">connected</option>
              <option value="error">error</option>
            </select>
          </div>
          <div className="field" style={{ flex: "1 1 220px" }}>
            <label htmlFor="iName">Display name</label>
            <input id="iName" value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="OpenAI" />
          </div>
          <button className="btn btn-primary" onClick={save} disabled={busy || !wsId}>
            Save
          </button>
        </div>
      </div>

      <div className="card">
        {items === null ? (
          <div className="skeleton" />
        ) : items.length === 0 ? (
          <div className="empty">
            <h3>No integrations recorded</h3>
            <p>Use the form above to record a provider's status for this workspace.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Provider</th>
                <th>Name</th>
                <th>Status</th>
                <th>Last checked</th>
              </tr>
            </thead>
            <tbody>
              {items.map((i) => (
                <tr key={i.id}>
                  <td style={{ fontWeight: 600 }}>{i.provider}</td>
                  <td className="secondary">{i.display_name ?? "—"}</td>
                  <td>
                    <span
                      className={
                        i.status === "connected"
                          ? "badge badge-ok"
                          : i.status === "error"
                            ? "badge badge-error"
                            : i.status === "configured"
                              ? "badge badge-warn"
                              : "badge"
                      }
                    >
                      {i.status}
                    </span>
                  </td>
                  <td className="secondary">
                    {i.last_checked_at ? new Date(i.last_checked_at).toLocaleString("en-IN") : "—"}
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
