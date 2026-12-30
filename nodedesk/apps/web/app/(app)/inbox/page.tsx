"use client";

import { useEffect, useState } from "react";
import { apiFetch, type InboxItem } from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

export default function InboxPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [items, setItems] = useState<InboxItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  useEffect(() => {
    if (!wsId) return;
    apiFetch<InboxItem[]>(`/workspaces/${wsId}/inbox`)
      .then(setItems)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the inbox"));
  }, [wsId]);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Unified Inbox</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Support conversations and lead conversations in one list, newest activity first.
          </p>
        </div>
        <WorkspaceSelect workspaces={workspaces} value={wsId} onChange={setWsId} />
      </div>

      {error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      <div className="card">
        {items === null ? (
          <div className="skeleton" />
        ) : items.length === 0 ? (
          <div className="empty">
            <h3>No conversations yet</h3>
            <p>Conversations from the support widget, WhatsApp and leads appear here.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Kind</th>
                <th>Channel</th>
                <th>Status</th>
                <th>Last message</th>
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {items.map((i) => (
                <tr key={`${i.kind}-${i.id}`}>
                  <td style={{ fontWeight: 600 }}>{i.kind}</td>
                  <td className="secondary">{i.channel}</td>
                  <td>
                    <span className={i.status === "escalated" ? "badge badge-warn" : "badge"}>{i.status}</span>
                  </td>
                  <td style={{ maxWidth: 420 }}>{i.last_message ?? "—"}</td>
                  <td className="secondary">{new Date(i.updated_at).toLocaleString("en-IN")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
