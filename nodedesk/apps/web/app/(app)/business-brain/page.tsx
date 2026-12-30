"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch, type Fact } from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

export default function BusinessBrainPage() {
  const { workspaces, error: listError } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [facts, setFacts] = useState<Fact[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [key, setKey] = useState("");
  const [value, setValue] = useState("");
  const [category, setCategory] = useState("general");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const load = useCallback(async (id: string) => {
    try {
      setFacts(await apiFetch<Fact[]>(`/workspaces/${id}/facts`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load facts");
    }
  }, []);

  useEffect(() => {
    if (wsId) load(wsId);
  }, [wsId, load]);

  async function propose(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    let parsed: unknown = value;
    try {
      parsed = JSON.parse(value);
    } catch {
      parsed = value; // plain text value
    }
    try {
      const res = await apiFetch<{ conflict: boolean }>(`/workspaces/${wsId}/facts`, {
        method: "POST",
        body: JSON.stringify({ key, value: parsed, category }),
      });
      setNotice(res.conflict ? "Conflicting proposal recorded — the verified value was kept." : "Fact proposed.");
      setKey("");
      setValue("");
      await load(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not propose the fact");
    } finally {
      setBusy(false);
    }
  }

  async function verify(id: string) {
    setError(null);
    try {
      await apiFetch(`/facts/${id}/verify`, { method: "POST" });
      await load(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not verify the fact");
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Business Brain</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            One verified knowledge layer per workspace. Every module reads these facts.
          </p>
        </div>
        <WorkspaceSelect workspaces={workspaces} value={wsId} onChange={setWsId} />
      </div>

      {listError || error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {listError ?? error}
        </div>
      ) : null}
      {notice ? <p className="secondary" style={{ marginTop: 0 }}>{notice}</p> : null}

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 12px", fontSize: 17 }}>Propose a fact</h2>
        <form onSubmit={propose} style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end" }}>
          <div className="field" style={{ flex: "1 1 200px" }}>
            <label htmlFor="factKey">Key</label>
            <input id="factKey" required value={key} onChange={(e) => setKey(e.target.value)} placeholder="appointment_fee" />
          </div>
          <div className="field" style={{ flex: "1 1 240px" }}>
            <label htmlFor="factValue">Value (JSON or plain text)</label>
            <input id="factValue" required value={value} onChange={(e) => setValue(e.target.value)} placeholder='{"amount": 500, "currency": "INR"}' />
          </div>
          <div className="field">
            <label htmlFor="factCategory">Category</label>
            <input id="factCategory" value={category} onChange={(e) => setCategory(e.target.value)} />
          </div>
          <button className="btn btn-primary" type="submit" disabled={busy || !wsId}>
            {busy ? "Saving…" : "Propose"}
          </button>
        </form>
      </div>

      <div className="card">
        <h2 style={{ margin: "0 0 12px", fontSize: 17 }}>Facts</h2>
        {facts === null ? (
          <div style={{ display: "grid", gap: 10 }}>
            <div className="skeleton" />
            <div className="skeleton" />
          </div>
        ) : facts.length === 0 ? (
          <div className="empty">
            <h3>No facts yet</h3>
            <p>Propose the first fact above; a person verifies it before modules use it.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Key</th>
                <th>Value</th>
                <th>Category</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {facts.map((fact) => (
                <tr key={fact.id}>
                  <td style={{ fontWeight: 600 }}>{fact.key}</td>
                  <td className="secondary">{JSON.stringify(fact.value)}</td>
                  <td className="secondary">{fact.category}</td>
                  <td>
                    <span className={fact.status === "verified" ? "badge badge-ok" : "badge badge-warn"}>
                      {fact.status}
                    </span>
                  </td>
                  <td>
                    {fact.status === "proposed" ? (
                      <button className="btn" onClick={() => verify(fact.id)}>Verify</button>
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
