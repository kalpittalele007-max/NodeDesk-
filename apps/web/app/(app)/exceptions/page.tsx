"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch, type ExceptionItem } from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

function severityClass(severity: string) {
  if (severity === "critical" || severity === "high") return "badge badge-error";
  if (severity === "medium") return "badge badge-warn";
  return "badge";
}

export default function ExceptionsPage() {
  const { workspaces, error: listError } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [items, setItems] = useState<ExceptionItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const load = useCallback(async (id: string) => {
    try {
      setItems(await apiFetch<ExceptionItem[]>(`/workspaces/${id}/exceptions`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load exceptions");
    }
  }, []);

  useEffect(() => {
    if (wsId) load(wsId);
  }, [wsId, load]);

  async function setStatus(id: string, status: string) {
    setError(null);
    try {
      await apiFetch(`/exceptions/${id}/status`, {
        method: "POST",
        body: JSON.stringify({ status }),
      });
      await load(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the exception");
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Exception Intelligence</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Problems that need attention, each with a plain explanation and a suggested resolution.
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
            <h3>No open exceptions</h3>
            <p>Nothing is failing in this workspace right now.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Exception</th>
                <th>Severity</th>
                <th>Seen</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{item.title}</div>
                    <div className="muted" style={{ fontSize: 12 }}>{item.explanation}</div>
                    {item.suggested_resolution ? (
                      <div className="secondary" style={{ fontSize: 12, marginTop: 4 }}>
                        Suggested: {item.suggested_resolution}
                      </div>
                    ) : null}
                  </td>
                  <td>
                    <span className={severityClass(item.severity)}>{item.severity}</span>
                  </td>
                  <td className="secondary">×{item.occurrence_count}</td>
                  <td>
                    <span className={item.status === "open" ? "badge badge-warn" : "badge badge-ok"}>
                      {item.status}
                    </span>
                  </td>
                  <td>
                    {item.status === "open" ? (
                      <button className="btn" onClick={() => setStatus(item.id, "resolved")}>
                        Resolve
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
