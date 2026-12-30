"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch, type Simulation, type Workflow } from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

export default function SimulatorPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [workflows, setWorkflows] = useState<Workflow[] | null>(null);
  const [wfId, setWfId] = useState("");
  const [sims, setSims] = useState<Simulation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  useEffect(() => {
    if (!wsId) return;
    apiFetch<Workflow[]>(`/workspaces/${wsId}/workflows`)
      .then((list) => {
        setWorkflows(list);
        if (list.length > 0) setWfId(list[0].id);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load workflows"));
  }, [wsId]);

  const loadSims = useCallback(async (id: string) => {
    try {
      setSims(await apiFetch<Simulation[]>(`/workflows/${id}/simulations`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load simulations");
    }
  }, []);

  useEffect(() => {
    if (wfId) loadSims(wfId);
  }, [wfId, loadSims]);

  async function runSimulator() {
    if (!wfId) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch<Simulation[]>(`/workflows/${wfId}/simulate`, { method: "POST", body: "{}" });
      await loadSims(wfId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Simulation failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Workflow Simulator</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Test a workflow against scenarios. Simulation never calls an integration and never touches production.
          </p>
        </div>
        <WorkspaceSelect workspaces={workspaces} value={wsId} onChange={setWsId} />
      </div>

      {error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      <div className="card" style={{ marginBottom: 20, display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end" }}>
        <div className="field" style={{ flex: "1 1 280px" }}>
          <label htmlFor="simWf">Workflow</label>
          <select id="simWf" value={wfId} onChange={(e) => setWfId(e.target.value)}>
            {(workflows ?? []).map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
          </select>
        </div>
        <button className="btn btn-primary" onClick={runSimulator} disabled={busy || !wfId}>
          {busy ? "Simulating…" : "Run all scenarios"}
        </button>
      </div>

      <div className="card">
        {sims === null ? (
          <div className="skeleton" />
        ) : sims.length === 0 ? (
          <div className="empty">
            <h3>No simulations yet</h3>
            <p>Run the scenarios for a workflow to see the results.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Scenario</th>
                <th>Result</th>
                <th>Summary</th>
                <th>Steps</th>
                <th>Est. cost</th>
              </tr>
            </thead>
            <tbody>
              {sims.map((s) => (
                <tr key={s.id}>
                  <td>{s.scenario}</td>
                  <td>
                    <span className={s.passed ? "badge badge-ok" : "badge badge-error"}>
                      {s.passed ? "pass" : "fail"}
                    </span>
                  </td>
                  <td className="secondary">{s.summary}</td>
                  <td className="secondary">{s.steps.length}</td>
                  <td className="secondary">${(s.estimated_cost_micros / 1_000_000).toFixed(4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
