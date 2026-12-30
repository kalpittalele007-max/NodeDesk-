"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiFetch, type Organization, type Workspace } from "@/lib/api";

const MODULES = [
  { name: "Invoice & Document Processor", phase: 3 },
  { name: "Lead Qualifier & Appointment Booker", phase: 5 },
  { name: "Smart Support Agent", phase: 4 },
  { name: "Review & Competitor Monitor", phase: 6 },
  { name: "AI Voice Receptionist", phase: 7 },
];

export default function DashboardPage() {
  const [orgs, setOrgs] = useState<Organization[] | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const list = await apiFetch<Organization[]>("/organizations");
        const nested = await Promise.all(
          list.map((org) => apiFetch<Workspace[]>(`/organizations/${org.id}/workspaces`)),
        );
        if (cancelled) return;
        setOrgs(list);
        setWorkspaces(nested.flat());
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load the dashboard");
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, []);

  const loading = orgs === null && !error;
  const activeClients = workspaces?.filter((w) => w.status === "active").length ?? 0;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Agency Command Center</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Portfolio view across every client workspace.
          </p>
        </div>
        <Link className="btn btn-primary" href="/workspaces">
          Manage client workspaces
        </Link>
      </div>

      {error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      <div className="kpi-grid">
        <div className="card">
          <div className="kpi-label">Organisations</div>
          <div className="kpi-value">{loading ? "…" : (orgs?.length ?? 0)}</div>
          <div className="kpi-note">Your agency account</div>
        </div>
        <div className="card">
          <div className="kpi-label">Active client workspaces</div>
          <div className="kpi-value">{loading ? "…" : activeClients}</div>
          <div className="kpi-note">Live workspaces you can access</div>
        </div>
        <div className="card">
          <div className="kpi-label">Pending approvals</div>
          <div className="kpi-value">—</div>
          <div className="kpi-note">No modules enabled yet</div>
        </div>
        <div className="card">
          <div className="kpi-label">Failed executions</div>
          <div className="kpi-value">—</div>
          <div className="kpi-note">No modules enabled yet</div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 4px", fontSize: 17 }}>Module health</h2>
        <p className="muted" style={{ margin: "0 0 12px", fontSize: 13 }}>
          The five AI business modules ship in later phases. Nothing here is connected yet.
        </p>
        <table className="table">
          <thead>
            <tr>
              <th>Module</th>
              <th>Status</th>
              <th>Ships in</th>
            </tr>
          </thead>
          <tbody>
            {MODULES.map((m) => (
              <tr key={m.name}>
                <td>{m.name}</td>
                <td>
                  <span className="badge">Not built yet</span>
                </td>
                <td className="secondary">Phase {m.phase}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h2 style={{ margin: "0 0 4px", fontSize: 17 }}>Client workspaces</h2>
        <p className="muted" style={{ margin: "0 0 12px", fontSize: 13 }}>
          Every client gets an isolated workspace: its own knowledge, integrations, workflows and audit history.
        </p>

        {loading ? (
          <div style={{ display: "grid", gap: 10 }}>
            <div className="skeleton" />
            <div className="skeleton" />
            <div className="skeleton" />
          </div>
        ) : workspaces && workspaces.length > 0 ? (
          <table className="table">
            <thead>
              <tr>
                <th>Client</th>
                <th>Kind</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {workspaces.slice(0, 8).map((w) => (
                <tr key={w.id}>
                  <td>{w.name}</td>
                  <td className="secondary">{w.kind}</td>
                  <td>
                    <span className={`badge ${w.status === "active" ? "badge-ok" : "badge-warn"}`}>
                      {w.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="empty">
            <h3>No client workspaces yet</h3>
            <p>Create your first client workspace to start isolating that client&apos;s data.</p>
            <Link className="btn btn-primary" href="/workspaces">
              Create a workspace
            </Link>
          </div>
        )}
      </div>
    </>
  );
}
