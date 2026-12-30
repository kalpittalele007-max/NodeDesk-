"use client";

import { useCallback, useEffect, useState } from "react";
import {
  apiFetch,
  type Organization,
  type Simulation,
  type Workflow,
  type WorkflowRun,
  type WorkflowTemplate,
} from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

const KIND_ICON: Record<string, string> = {
  ai: "AI",
  validation: "CHECK",
  knowledge: "KB",
  approval: "GATE",
  action: "ACT",
  notify: "MSG",
};

export default function WorkflowBuilderPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [orgId, setOrgId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [description, setDescription] = useState("");
  const [workflows, setWorkflows] = useState<Workflow[] | null>(null);
  const [active, setActive] = useState<Workflow | null>(null);
  const [sims, setSims] = useState<Simulation[] | null>(null);
  const [runs, setRuns] = useState<WorkflowRun[] | null>(null);
  const [templates, setTemplates] = useState<WorkflowTemplate[] | null>(null);

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  useEffect(() => {
    apiFetch<Organization[]>("/organizations")
      .then((list) => {
        if (list.length > 0) setOrgId(list[0].id);
      })
      .catch(() => undefined);
  }, []);

  const loadAll = useCallback(async (id: string) => {
    try {
      setWorkflows(await apiFetch<Workflow[]>(`/workspaces/${id}/workflows`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load workflows");
    }
  }, []);

  useEffect(() => {
    if (wsId) loadAll(wsId);
  }, [wsId, loadAll]);

  useEffect(() => {
    if (orgId) {
      apiFetch<WorkflowTemplate[]>(`/organizations/${orgId}/workflow-templates`)
        .then(setTemplates)
        .catch(() => undefined);
    }
  }, [orgId]);

  async function openWorkflow(id: string) {
    setError(null);
    try {
      const wf = await apiFetch<Workflow>(`/workflows/${id}`);
      setActive(wf);
      setSims(await apiFetch<Simulation[]>(`/workflows/${id}/simulations`));
      setRuns(await apiFetch<WorkflowRun[]>(`/workflows/${id}/runs`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open the workflow");
    }
  }

  async function propose() {
    if (description.trim().length < 10) return;
    setBusy(true);
    setError(null);
    try {
      const wf = await apiFetch<Workflow>(`/workspaces/${wsId}/workflows/from-description`, {
        method: "POST",
        body: JSON.stringify({ description: description.trim() }),
      });
      setDescription("");
      await loadAll(wsId);
      await openWorkflow(wf.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not draft the workflow");
    } finally {
      setBusy(false);
    }
  }

  async function simulate() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch<Simulation[]>(`/workflows/${active.id}/simulate`, { method: "POST", body: "{}" });
      setSims(await apiFetch<Simulation[]>(`/workflows/${active.id}/simulations`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not simulate");
    } finally {
      setBusy(false);
    }
  }

  async function requestActivation() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const wf = await apiFetch<Workflow>(`/workflows/${active.id}/request-activation`, { method: "POST" });
      setActive(wf);
      await loadAll(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not request activation");
    } finally {
      setBusy(false);
    }
  }

  async function recordRun() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch<WorkflowRun>(`/workflows/${active.id}/runs`, {
        method: "POST",
        body: JSON.stringify({ input: {} }),
      });
      setRuns(await apiFetch<WorkflowRun[]>(`/workflows/${active.id}/runs`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not record the run");
    } finally {
      setBusy(false);
    }
  }

  async function cloneTemplate(id: string) {
    setBusy(true);
    setError(null);
    try {
      const wf = await apiFetch<Workflow>(`/workflow-templates/${id}/clone`, {
        method: "POST",
        body: JSON.stringify({ workspace_id: wsId }),
      });
      await loadAll(wsId);
      await openWorkflow(wf.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not clone the template");
    } finally {
      setBusy(false);
    }
  }

  const definition = active?.definition;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Workflow Builder</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Describe a process in plain English, review the proposed steps, simulate it, then ask for activation.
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
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Describe a process</h2>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <div className="field" style={{ flex: "1 1 420px" }}>
            <label htmlFor="wfDesc">In plain English</label>
            <input
              id="wfDesc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="When a customer requests a consultation, qualify the lead, check the calendar, suggest a slot, and ask staff for approval before confirming."
            />
          </div>
          <button className="btn btn-primary" onClick={propose} disabled={busy || !wsId} style={{ alignSelf: "flex-end" }}>
            {busy ? "Working…" : "Propose workflow"}
          </button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Workflows</h2>
        {workflows === null ? (
          <div className="skeleton" />
        ) : workflows.length === 0 ? (
          <div className="empty">
            <h3>No workflows yet</h3>
            <p>Describe a process above, or start from a template.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Workflow</th>
                <th>Trigger</th>
                <th>Steps</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {workflows.map((w) => (
                <tr key={w.id} onClick={() => openWorkflow(w.id)} style={{ cursor: "pointer", fontWeight: active?.id === w.id ? 600 : 400 }}>
                  <td>{w.name}</td>
                  <td className="secondary">{w.definition?.trigger ?? "—"}</td>
                  <td>{w.definition?.steps?.length ?? 0}</td>
                  <td>
                    <span
                      className={
                        w.status === "active"
                          ? "badge badge-ok"
                          : w.status === "pending_approval"
                            ? "badge badge-warn"
                            : w.status === "paused"
                              ? "badge badge-error"
                              : "badge"
                      }
                    >
                      {w.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {active && definition ? (
        <div className="card" style={{ marginBottom: 20 }}>
          <h2 style={{ margin: "0 0 4px", fontSize: 17 }}>{active.name}</h2>
          <p className="muted" style={{ margin: "0 0 12px", fontSize: 13 }}>
            Trigger: {definition.trigger}
            {definition.trigger_detail ? ` — ${definition.trigger_detail}` : ""}
          </p>

          <div style={{ display: "grid", gap: 8, marginBottom: 14 }}>
            {definition.steps?.map((step, i) => (
              <div key={i} className="card" style={{ padding: 12, display: "flex", gap: 10, alignItems: "flex-start" }}>
                <span className="badge">{KIND_ICON[step.kind] ?? step.kind}</span>
                <div>
                  <div style={{ fontWeight: 600 }}>{step.name}</div>
                  <div className="muted" style={{ fontSize: 12 }}>
                    {step.description}
                    {step.module ? ` · ${step.module}` : ""}
                    {step.on_failure ? ` · on failure: ${step.on_failure}` : ""}
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 10 }}>
            <span className="badge badge-ok">gates: {definition.approval_gates?.join(", ") || "none"}</span>
            <span className="badge">integrations: {definition.required_integrations?.join(", ") || "none"}</span>
            <span className="badge">est. ${(definition.estimated_cost_per_run_micros / 1_000_000).toFixed(4)} / run</span>
          </div>

          {definition.missing_configuration?.length > 0 ? (
            <div className="error-box" style={{ marginBottom: 12 }}>
              Missing configuration: {definition.missing_configuration.join(" · ")}
            </div>
          ) : null}

          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <button className="btn" onClick={simulate} disabled={busy}>
              Run simulator
            </button>
            {active.status === "draft" ? (
              <button className="btn btn-primary" onClick={requestActivation} disabled={busy}>
                Request activation (goes to the Approval Queue)
              </button>
            ) : null}
            {active.status === "active" ? (
              <button className="btn" onClick={recordRun} disabled={busy}>
                Record a run (stops at the approval gate)
              </button>
            ) : null}
          </div>

          {sims && sims.length > 0 ? (
            <>
              <h3 style={{ margin: "18px 0 8px", fontSize: 14 }}>Simulation results — never production</h3>
              <table className="table">
                <thead>
                  <tr>
                    <th>Scenario</th>
                    <th>Result</th>
                    <th>Summary</th>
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
                      <td className="secondary">${(s.estimated_cost_micros / 1_000_000).toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : null}

          {runs && runs.length > 0 ? (
            <>
              <h3 style={{ margin: "18px 0 8px", fontSize: 14 }}>Runs</h3>
              <table className="table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Type</th>
                    <th>Started</th>
                    <th>Replay</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <span className={r.status === "succeeded" ? "badge badge-ok" : "badge badge-warn"}>{r.status}</span>
                      </td>
                      <td className="secondary">{r.is_simulation ? "replay (simulation)" : "run"}</td>
                      <td className="secondary">{new Date(r.started_at).toLocaleString("en-IN")}</td>
                      <td>
                        {r.is_simulation ? (
                          <span className="muted">—</span>
                        ) : (
                          <button
                            className="btn"
                            onClick={async () => {
                              await apiFetch(`/workflow-runs/${r.id}/replay`, { method: "POST" });
                              if (active) await openWorkflow(active.id);
                            }}
                          >
                            Replay
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : null}
        </div>
      ) : null}

      <div className="card">
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Templates</h2>
        {templates === null ? (
          <div className="skeleton" />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Template</th>
                <th>Category</th>
                <th>Steps</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {templates.map((t) => (
                <tr key={t.id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{t.name}</div>
                    <div className="muted" style={{ fontSize: 12 }}>{t.description}</div>
                  </td>
                  <td className="secondary">{t.category}</td>
                  <td>{t.definition?.steps?.length ?? 0}</td>
                  <td>
                    <button className="btn" onClick={() => cloneTemplate(t.id)} disabled={busy || !wsId}>
                      Use template
                    </button>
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
