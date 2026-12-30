"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch, type Organization, type Workspace } from "@/lib/api";

function slugify(value: string) {
  return value
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/(^-|-$)/g, "")
    .slice(0, 60);
}

export default function WorkspacesPage() {
  const [orgs, setOrgs] = useState<Organization[] | null>(null);
  const [selectedOrg, setSelectedOrg] = useState<string>("");
  const [workspaces, setWorkspaces] = useState<Workspace[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [orgName, setOrgName] = useState("");
  const [wsName, setWsName] = useState("");
  const [busy, setBusy] = useState(false);

  const loadOrgs = useCallback(async () => {
    try {
      const list = await apiFetch<Organization[]>("/organizations");
      setOrgs(list);
      setSelectedOrg((current) => current || list[0]?.id || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load organisations");
    }
  }, []);

  const loadWorkspaces = useCallback(async (orgId: string) => {
    if (!orgId) {
      setWorkspaces([]);
      return;
    }
    try {
      const list = await apiFetch<Workspace[]>(`/organizations/${orgId}/workspaces`);
      setWorkspaces(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load workspaces");
    }
  }, []);

  useEffect(() => {
    loadOrgs();
  }, [loadOrgs]);

  useEffect(() => {
    loadWorkspaces(selectedOrg);
  }, [selectedOrg, loadWorkspaces]);

  async function createOrg(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const org = await apiFetch<Organization>("/organizations", {
        method: "POST",
        body: JSON.stringify({ name: orgName, slug: slugify(orgName) }),
      });
      setOrgName("");
      await loadOrgs();
      setSelectedOrg(org.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the organisation");
    } finally {
      setBusy(false);
    }
  }

  async function createWorkspace(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedOrg) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch<Workspace>(`/organizations/${selectedOrg}/workspaces`, {
        method: "POST",
        body: JSON.stringify({ name: wsName, slug: slugify(wsName), kind: "client" }),
      });
      setWsName("");
      await loadWorkspaces(selectedOrg);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the workspace");
    } finally {
      setBusy(false);
    }
  }

  async function setStatus(ws: Workspace, status: string) {
    setError(null);
    try {
      const updated = await apiFetch<Workspace>(`/workspaces/${ws.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      setWorkspaces((list) => (list ?? []).map((w) => (w.id === ws.id ? updated : w)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the workspace");
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Client Workspaces</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Each client workspace is isolated: its data is only visible to people you authorise.
          </p>
        </div>
      </div>

      {error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      {orgs && orgs.length === 0 ? (
        <div className="card" style={{ marginBottom: 20 }}>
          <h2 style={{ margin: "0 0 6px", fontSize: 17 }}>Create your agency organisation</h2>
          <p className="muted" style={{ margin: "0 0 14px", fontSize: 13 }}>
            The organisation holds your team, your billing and every client workspace.
          </p>
          <form onSubmit={createOrg} style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <div className="field" style={{ flex: "1 1 260px" }}>
              <label htmlFor="orgName">Organisation name</label>
              <input
                id="orgName"
                required
                minLength={2}
                value={orgName}
                onChange={(e) => setOrgName(e.target.value)}
                placeholder="e.g. Brightline Digital"
              />
            </div>
            <button className="btn btn-primary" type="submit" disabled={busy} style={{ alignSelf: "flex-end" }}>
              {busy ? "Creating…" : "Create organisation"}
            </button>
          </form>
        </div>
      ) : null}

      {orgs && orgs.length > 0 ? (
        <>
          <div className="card" style={{ marginBottom: 20 }}>
            <h2 style={{ margin: "0 0 6px", fontSize: 17 }}>Add a client workspace</h2>
            <p className="muted" style={{ margin: "0 0 14px", fontSize: 13 }}>
              A workspace is one client business. It starts empty — no modules are enabled until a later phase.
            </p>
            <form onSubmit={createWorkspace} style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <div className="field">
                <label htmlFor="orgSelect">Organisation</label>
                <select
                  id="orgSelect"
                  value={selectedOrg}
                  onChange={(e) => setSelectedOrg(e.target.value)}
                >
                  {orgs.map((org) => (
                    <option key={org.id} value={org.id}>
                      {org.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field" style={{ flex: "1 1 260px" }}>
                <label htmlFor="wsName">Client business name</label>
                <input
                  id="wsName"
                  required
                  minLength={2}
                  value={wsName}
                  onChange={(e) => setWsName(e.target.value)}
                  placeholder="e.g. Sharma Dental Clinic"
                />
              </div>
              <button className="btn btn-primary" type="submit" disabled={busy} style={{ alignSelf: "flex-end" }}>
                {busy ? "Creating…" : "Create workspace"}
              </button>
            </form>
          </div>

          <div className="card">
            <h2 style={{ margin: "0 0 12px", fontSize: 17 }}>Workspaces</h2>

            {workspaces === null ? (
              <div style={{ display: "grid", gap: 10 }}>
                <div className="skeleton" />
                <div className="skeleton" />
              </div>
            ) : workspaces.length === 0 ? (
              <div className="empty">
                <h3>No client workspaces yet</h3>
                <p>Use the form above to create the first one.</p>
              </div>
            ) : (
              <table className="table">
                <thead>
                  <tr>
                    <th>Client</th>
                    <th>Slug</th>
                    <th>Status</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {workspaces.map((w) => (
                    <tr key={w.id}>
                      <td>{w.name}</td>
                      <td className="secondary">{w.slug}</td>
                      <td>
                        <span className={`badge ${w.status === "active" ? "badge-ok" : "badge-warn"}`}>
                          {w.status}
                        </span>
                      </td>
                      <td>
                        <button
                          className="btn"
                          onClick={() => setStatus(w, w.status === "active" ? "paused" : "active")}
                        >
                          {w.status === "active" ? "Pause" : "Activate"}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      ) : null}
    </>
  );
}
