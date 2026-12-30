"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch, type Approval } from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

function statusClass(status: string) {
  if (status === "approved" || status === "executed" || status === "verified") return "badge badge-ok";
  if (status === "rejected" || status === "expired") return "badge badge-error";
  return "badge badge-warn";
}

export default function ApprovalsPage() {
  const { workspaces, error: listError } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [items, setItems] = useState<Approval[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const load = useCallback(async (id: string) => {
    try {
      setItems(await apiFetch<Approval[]>(`/workspaces/${id}/approvals`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the approval queue");
    }
  }, []);

  useEffect(() => {
    if (wsId) load(wsId);
  }, [wsId, load]);

  async function decide(id: string, decision: "approve" | "reject") {
    setBusy(id);
    setError(null);
    try {
      await apiFetch(`/approvals/${id}/decisions`, {
        method: "POST",
        body: JSON.stringify({ decision }),
      });
      await load(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not record the decision");
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Approval Queue</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            One queue for every module. Approving does not execute anything — execution is recorded separately.
          </p>
        </div>
        <WorkspaceSelect workspaces={workspaces} value={wsId} onChange={setWsId} />
      </div>

      {listError || error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {listError ?? error}
        </div>
      ) : null}

      <div className="card">
        {items === null ? (
          <div style={{ display: "grid", gap: 10 }}>
            <div className="skeleton" />
            <div className="skeleton" />
          </div>
        ) : items.length === 0 ? (
          <div className="empty">
            <h3>Nothing waiting for approval</h3>
            <p>When a module proposes an action that needs a human, it appears here.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Request</th>
                <th>Module</th>
                <th>Risk</th>
                <th>Status</th>
                <th>Decision</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{item.title}</div>
                    <div className="muted" style={{ fontSize: 12 }}>{item.summary}</div>
                  </td>
                  <td className="secondary">{item.module}</td>
                  <td>
                    <span className={item.risk_level === "high" ? "badge badge-error" : "badge"}>
                      {item.risk_level}
                    </span>
                  </td>
                  <td>
                    <span className={statusClass(item.status)}>{item.status}</span>
                  </td>
                  <td>
                    {item.status === "needs_approval" ? (
                      <div style={{ display: "flex", gap: 8 }}>
                        <button
                          className="btn btn-primary"
                          disabled={busy === item.id}
                          onClick={() => decide(item.id, "approve")}
                        >
                          Approve
                        </button>
                        <button
                          className="btn"
                          disabled={busy === item.id}
                          onClick={() => decide(item.id, "reject")}
                        >
                          Reject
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
    </>
  );
}
