"use client";

import { useCallback, useEffect, useState } from "react";
import {
  apiFetch,
  type ExceptionSummaryRow,
  type Organization,
  type PortfolioCard,
  type PortfolioSummary,
  type Profitability,
  type Roi,
} from "@/lib/api";

function healthClass(status: string) {
  if (status === "healthy") return "badge badge-ok";
  if (status === "needs_attention") return "badge badge-warn";
  if (status === "critical") return "badge badge-error";
  return "badge";
}

export default function PerformancePage() {
  const [orgs, setOrgs] = useState<Organization[] | null>(null);
  const [orgId, setOrgId] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [summary, setSummary] = useState<PortfolioSummary | null>(null);
  const [cards, setCards] = useState<PortfolioCard[] | null>(null);
  const [exceptions, setExceptions] = useState<ExceptionSummaryRow[] | null>(null);
  const [profit, setProfit] = useState<Profitability[] | null>(null);
  const [roi, setRoi] = useState<Roi | null>(null);
  const [roiWs, setRoiWs] = useState("");

  useEffect(() => {
    apiFetch<Organization[]>("/organizations")
      .then((list) => {
        setOrgs(list);
        if (list.length > 0) setOrgId(list[0].id);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load organisations"));
  }, []);

  const loadOrg = useCallback(async (id: string) => {
    try {
      const [s, c, e, p] = await Promise.all([
        apiFetch<PortfolioSummary>(`/organizations/${id}/portfolio/summary`),
        apiFetch<PortfolioCard[]>(`/organizations/${id}/portfolio`),
        apiFetch<ExceptionSummaryRow[]>(`/organizations/${id}/exceptions/summary`),
        apiFetch<Profitability[]>(`/organizations/${id}/profitability`),
      ]);
      setSummary(s);
      setCards(c);
      setExceptions(e);
      setProfit(p);
      if (c.length > 0) setRoiWs(c[0].workspace_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the portfolio");
    }
  }, []);

  useEffect(() => {
    if (orgId) loadOrg(orgId);
  }, [orgId, loadOrg]);

  const loadRoi = useCallback(async (wsId: string) => {
    try {
      setRoi(await apiFetch<Roi>(`/workspaces/${wsId}/roi`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the ROI report");
    }
  }, []);

  useEffect(() => {
    if (roiWs) loadRoi(roiWs);
  }, [roiWs, loadRoi]);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Performance &amp; ROI</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Portfolio health, costs, margins and measured outcomes across every client workspace.
          </p>
        </div>
        <label className="secondary" style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
          Organisation
          <select value={orgId} onChange={(e) => setOrgId(e.target.value)}>
            {(orgs ?? []).map((o) => (
              <option key={o.id} value={o.id}>
                {o.name}
              </option>
            ))}
          </select>
        </label>
      </div>

      {error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      {summary ? (
        <div className="kpi-grid">
          <div className="card">
            <div className="kpi-label">Clients</div>
            <div className="kpi-value">{summary.clients}</div>
            <div className="kpi-note">{summary.active_clients} active</div>
          </div>
          <div className="card">
            <div className="kpi-label">Health</div>
            <div className="kpi-value">{summary.health.healthy ?? 0} healthy</div>
            <div className="kpi-note">
              {summary.health.needs_attention ?? 0} need attention · {summary.health.critical ?? 0} critical
            </div>
          </div>
          <div className="card">
            <div className="kpi-label">AI cost (30 days)</div>
            <div className="kpi-value">${summary.ai_cost_usd.toFixed(2)}</div>
            <div className="kpi-note">across all clients</div>
          </div>
          <div className="card">
            <div className="kpi-label">Open exceptions</div>
            <div className="kpi-value">{summary.open_exceptions}</div>
            <div className="kpi-note">{summary.approvals_pending} approvals pending</div>
          </div>
        </div>
      ) : null}

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Client portfolio</h2>
        {cards === null ? (
          <div className="skeleton" />
        ) : cards.length === 0 ? (
          <div className="empty">
            <h3>No client workspaces yet</h3>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Client</th>
                <th>Health</th>
                <th>Modules</th>
                <th>Approvals</th>
                <th>AI cost</th>
                <th>Fee</th>
              </tr>
            </thead>
            <tbody>
              {cards.map((c) => (
                <tr key={c.workspace_id}>
                  <td style={{ fontWeight: 600 }}>{c.name}</td>
                  <td>
                    <span className={healthClass(c.health.status)}>{c.health.status}</span>
                    <div className="muted" style={{ fontSize: 12 }}>{c.health.reasons[0]}</div>
                  </td>
                  <td className="secondary">{c.active_modules.length > 0 ? c.active_modules.join(", ") : "—"}</td>
                  <td>{c.approvals_pending}</td>
                  <td>${c.ai_cost_usd.toFixed(2)}</td>
                  <td className="secondary">
                    {c.monthly_fee === null ? "not recorded" : `${c.currency} ${c.monthly_fee}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Cross-client exceptions</h2>
        {exceptions === null ? (
          <div className="skeleton" />
        ) : exceptions.length === 0 ? (
          <div className="empty">
            <p>No open exceptions across the portfolio.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Category</th>
                <th>Exceptions</th>
                <th>Clients</th>
                <th>Clients affected</th>
              </tr>
            </thead>
            <tbody>
              {exceptions.map((row) => (
                <tr key={row.category}>
                  <td style={{ fontWeight: 600 }}>
                    {row.category}
                    {row.has_high_severity ? <span className="badge badge-error" style={{ marginLeft: 8 }}>high</span> : null}
                  </td>
                  <td>{row.exceptions}</td>
                  <td>{row.clients}</td>
                  <td className="secondary">{row.client_names.join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Client profitability</h2>
        {profit === null ? (
          <div className="skeleton" />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Client</th>
                <th>Monthly fee</th>
                <th>AI cost</th>
                <th>Margin</th>
                <th>Note</th>
              </tr>
            </thead>
            <tbody>
              {profit.map((p) => (
                <tr key={p.workspace_id}>
                  <td style={{ fontWeight: 600 }}>{p.workspace_name}</td>
                  <td className="secondary">{p.monthly_fee === null ? "not recorded" : `${p.currency} ${p.monthly_fee}`}</td>
                  <td>${p.ai_cost_usd.toFixed(2)}</td>
                  <td>{p.margin === null ? "unknown" : `${p.currency} ${p.margin}`}</td>
                  <td className="muted" style={{ fontSize: 12 }}>{p.margin_note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card">
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Business ROI</h2>
        <div style={{ marginBottom: 12 }}>
          <label className="secondary" style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
            Client workspace
            <select value={roiWs} onChange={(e) => setRoiWs(e.target.value)}>
              {(cards ?? []).map((c) => (
                <option key={c.workspace_id} value={c.workspace_id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        </div>

        {roi === null ? (
          <div className="skeleton" />
        ) : (
          <>
            <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>Measured (last {roi.days} days)</h3>
            <div className="kpi-grid">
              <div className="card">
                <div className="kpi-label">Invoices processed</div>
                <div className="kpi-value">{roi.measured.invoices_processed}</div>
              </div>
              <div className="card">
                <div className="kpi-label">Appointments booked</div>
                <div className="kpi-value">{roi.measured.appointments_booked}</div>
              </div>
              <div className="card">
                <div className="kpi-label">Conversations handled</div>
                <div className="kpi-value">{roi.measured.conversations_handled}</div>
              </div>
              <div className="card">
                <div className="kpi-label">AI cost</div>
                <div className="kpi-value">${Number(roi.measured.ai_cost_usd).toFixed(2)}</div>
              </div>
            </div>

            <h3 style={{ margin: "16px 0 8px", fontSize: 14 }}>Estimated</h3>
            <table className="table">
              <tbody>
                <tr>
                  <td className="secondary">Estimated minutes saved</td>
                  <td>{roi.estimated.estimated_minutes_saved}</td>
                </tr>
                <tr>
                  <td className="secondary">Estimated hours saved</td>
                  <td>{roi.estimated.estimated_hours_saved}</td>
                </tr>
                <tr>
                  <td className="secondary">Estimated cost saved</td>
                  <td>
                    {roi.estimated.estimated_cost_saved === null
                      ? "set hourly_rate in the contract to estimate"
                      : roi.estimated.estimated_cost_saved}
                  </td>
                </tr>
              </tbody>
            </table>
            <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>{roi.estimated.note}</p>
          </>
        )}
      </div>
    </>
  );
}
