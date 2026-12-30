"use client";

import { useCallback, useEffect, useState } from "react";
import {
  apiFetch,
  type Branding,
  type Entitlement,
  type Onboarding,
  type Organization,
  type Plan,
} from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

export default function SettingsPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [orgId, setOrgId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [entitlements, setEntitlements] = useState<Entitlement[] | null>(null);
  const [branding, setBranding] = useState<Branding | null>(null);
  const [onboarding, setOnboarding] = useState<Onboarding | null>(null);
  const [planKey, setPlanKey] = useState("starter");
  const [inviteEmail, setInviteEmail] = useState("");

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

  useEffect(() => {
    if (!orgId) return;
    Promise.all([
      apiFetch<Plan[]>("/platform/plans"),
      apiFetch<Entitlement[]>(`/organizations/${orgId}/entitlements`),
      apiFetch<Branding>(`/organizations/${orgId}/branding`),
    ])
      .then(([p, e, b]) => {
        setPlans(p);
        setEntitlements(e);
        setBranding(b);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load settings"));
  }, [orgId]);

  const loadOnboarding = useCallback(async (id: string) => {
    try {
      setOnboarding(await apiFetch<Onboarding>(`/workspaces/${id}/onboarding`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load onboarding");
    }
  }, []);

  useEffect(() => {
    if (wsId) loadOnboarding(wsId);
  }, [wsId, loadOnboarding]);

  async function assignPlan() {
    if (!orgId || !wsId) return;
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      await apiFetch(`/organizations/${orgId}/entitlements`, {
        method: "PUT",
        body: JSON.stringify({ workspace_id: wsId, plan_key: planKey }),
      });
      setEntitlements(await apiFetch<Entitlement[]>(`/organizations/${orgId}/entitlements`));
      setNote("Plan assigned.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not assign the plan");
    } finally {
      setBusy(false);
    }
  }

  async function saveBranding() {
    if (!branding) return;
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const saved = await apiFetch<Branding>(`/organizations/${orgId}/branding`, {
        method: "PUT",
        body: JSON.stringify({
          display_name: branding.display_name,
          accent_color: branding.accent_color,
          custom_domain: branding.custom_domain,
          portal_enabled: branding.portal_enabled,
        }),
      });
      setBranding(saved);
      setNote("Branding saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save branding");
    } finally {
      setBusy(false);
    }
  }

  async function inviteClient() {
    if (!wsId || !inviteEmail.trim()) return;
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      await apiFetch(`/workspaces/${wsId}/portal/invite`, {
        method: "POST",
        body: JSON.stringify({ email: inviteEmail.trim() }),
      });
      setInviteEmail("");
      setNote("Client viewer added — they can now open the portal.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not invite the client");
    } finally {
      setBusy(false);
    }
  }

  const current = entitlements?.find((e) => e.workspace_id === wsId);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Settings &amp; Usage</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Onboarding, plan and usage limits, white-label branding and the client portal.
          </p>
        </div>
        <WorkspaceSelect workspaces={workspaces} value={wsId} onChange={setWsId} />
      </div>

      {error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}
      {note ? (
        <div className="card" style={{ marginBottom: 16, padding: 12 }}>
          {note}
        </div>
      ) : null}

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Onboarding</h2>
        {onboarding === null ? (
          <div className="skeleton" />
        ) : (
          <>
            <div className="kpi-label">{onboarding.percent}% complete</div>
            <div style={{ display: "grid", gap: 6, marginTop: 10 }}>
              {onboarding.steps.map((s) => (
                <div key={s.key} style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <span className={s.done ? "badge badge-ok" : "badge"}>{s.done ? "done" : "todo"}</span>
                  <span>{s.label}</span>
                </div>
              ))}
            </div>
          </>
        )}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Plan and usage</h2>
        {current ? (
          <p className="secondary" style={{ margin: "0 0 10px", fontSize: 13 }}>
            Current plan: <strong>{current.plan_name ?? "none"}</strong> · status {current.status ?? "—"} · AI cost $
            {current.usage?.ai_cost_usd.toFixed(2)} · {current.usage?.conversations} conversations this month
          </p>
        ) : (
          <p className="secondary" style={{ margin: "0 0 10px", fontSize: 13 }}>
            No plan assigned to this workspace — no usage limits are enforced.
          </p>
        )}
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end" }}>
          <div className="field" style={{ flex: "1 1 240px" }}>
            <label htmlFor="planSelect">Plan</label>
            <select id="planSelect" value={planKey} onChange={(e) => setPlanKey(e.target.value)}>
              {(plans ?? []).map((p) => (
                <option key={p.key} value={p.key}>
                  {p.name} — {p.currency} {p.monthly_price} · {p.limits.max_workspaces} workspaces · $
                  {p.limits.ai_cost_usd_per_month} AI · {p.limits.included_conversations} conversations
                </option>
              ))}
            </select>
          </div>
          <button className="btn btn-primary" onClick={assignPlan} disabled={busy || !orgId || !wsId}>
            Assign plan
          </button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>White-label branding</h2>
        {branding === null ? (
          <div className="skeleton" />
        ) : (
          <div className="form-grid">
            <div className="field">
              <label htmlFor="bName">Display name</label>
              <input
                id="bName"
                value={branding.display_name ?? ""}
                onChange={(e) => setBranding({ ...branding, display_name: e.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="bAccent">Accent colour</label>
              <input
                id="bAccent"
                value={branding.accent_color}
                onChange={(e) => setBranding({ ...branding, accent_color: e.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="bDomain">Custom domain</label>
              <input
                id="bDomain"
                value={branding.custom_domain ?? ""}
                onChange={(e) => setBranding({ ...branding, custom_domain: e.target.value })}
              />
            </div>
            <div className="field" style={{ alignSelf: "flex-end" }}>
              <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={branding.portal_enabled}
                  onChange={(e) => setBranding({ ...branding, portal_enabled: e.target.checked })}
                />
                Client portal enabled
              </label>
            </div>
          </div>
        )}
        <div style={{ marginTop: 12 }}>
          <button className="btn btn-primary" onClick={saveBranding} disabled={busy}>
            Save branding
          </button>
        </div>
      </div>

      <div className="card">
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Client portal</h2>
        <p className="muted" style={{ margin: "0 0 10px", fontSize: 13 }}>
          Invite a client contact (they need a NodeDesk account). They get read-only viewer access to this workspace.
        </p>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <div className="field" style={{ flex: "1 1 280px" }}>
            <label htmlFor="inviteEmail">Client email</label>
            <input
              id="inviteEmail"
              value={inviteEmail}
              onChange={(e) => setInviteEmail(e.target.value)}
              placeholder="client@company.com"
            />
          </div>
          <button className="btn" onClick={inviteClient} disabled={busy || !wsId} style={{ alignSelf: "flex-end" }}>
            Invite client viewer
          </button>
        </div>
      </div>
    </>
  );
}
