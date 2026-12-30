"use client";

import { useCallback, useEffect, useState } from "react";
import {
  apiFetch,
  type VoiceCall,
  type VoiceCallDetail,
  type VoiceMetrics,
  type VoiceSettings,
} from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

function fmt(iso: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

export default function VoicePage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [settings, setSettings] = useState<VoiceSettings | null>(null);
  const [calls, setCalls] = useState<VoiceCall[] | null>(null);
  const [metrics, setMetrics] = useState<VoiceMetrics | null>(null);
  const [detail, setDetail] = useState<VoiceCallDetail | null>(null);

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const loadAll = useCallback(async (id: string) => {
    try {
      const [s, c, m] = await Promise.all([
        apiFetch<VoiceSettings>(`/workspaces/${id}/voice/settings`),
        apiFetch<VoiceCall[]>(`/workspaces/${id}/voice/calls`),
        apiFetch<VoiceMetrics>(`/workspaces/${id}/voice/metrics`),
      ]);
      setSettings(s);
      setCalls(c);
      setMetrics(m);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the voice data");
    }
  }, []);

  useEffect(() => {
    if (wsId) loadAll(wsId);
  }, [wsId, loadAll]);

  async function saveSettings() {
    if (!settings) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await apiFetch<VoiceSettings>(`/workspaces/${wsId}/voice/settings`, {
        method: "PUT",
        body: JSON.stringify({
          enabled: settings.enabled,
          greeting: settings.greeting,
          voice: settings.voice,
          language: settings.language,
          recording_disclosure: settings.recording_disclosure,
          require_consent: settings.require_consent,
          transfer_number: settings.transfer_number,
          max_call_seconds: settings.max_call_seconds,
        }),
      });
      setSettings(saved);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the voice settings");
    } finally {
      setBusy(false);
    }
  }

  async function openCall(id: string) {
    setError(null);
    try {
      setDetail(await apiFetch<VoiceCallDetail>(`/voice/calls/${id}`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open the call");
    }
  }

  function patch<K extends keyof VoiceSettings>(key: K, value: VoiceSettings[K]) {
    setSettings((s) => (s ? { ...s, [key]: value } : s));
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>AI Voice Receptionist</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Inbound calls answered with the same knowledge base and calendar as the chat modules.
          </p>
        </div>
        <WorkspaceSelect workspaces={workspaces} value={wsId} onChange={setWsId} />
      </div>

      {error ? (
        <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
          {error}
        </div>
      ) : null}

      {metrics ? (
        <div className="kpi-grid">
          <div className="card">
            <div className="kpi-label">Calls (30 days)</div>
            <div className="kpi-value">{metrics.calls}</div>
            <div className="kpi-note">{metrics.answered} answered</div>
          </div>
          <div className="card">
            <div className="kpi-label">Booked</div>
            <div className="kpi-value">{metrics.booked}</div>
            <div className="kpi-note">
              {metrics.booking_completion_rate > 0
                ? `${Math.round(metrics.booking_completion_rate * 100)}% of answered calls`
                : "no bookings yet"}
            </div>
          </div>
          <div className="card">
            <div className="kpi-label">Time to first audio · p50</div>
            <div className="kpi-value">{metrics.ttfa_p50_ms === null ? "—" : `${metrics.ttfa_p50_ms} ms`}</div>
            <div className="kpi-note">p95 {metrics.ttfa_p95_ms === null ? "—" : `${metrics.ttfa_p95_ms} ms`}</div>
          </div>
          <div className="card">
            <div className="kpi-label">Handoffs · Failed</div>
            <div className="kpi-value">
              {metrics.handoff} · {metrics.failed}
            </div>
            <div className="kpi-note">{metrics.turns_measured} turns measured</div>
          </div>
        </div>
      ) : null}

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Receptionist settings</h2>
        {settings === null ? (
          <div className="skeleton" />
        ) : (
          <div style={{ display: "grid", gap: 12 }}>
            <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <input type="checkbox" checked={settings.enabled} onChange={(e) => patch("enabled", e.target.checked)} />
              Answer calls for this workspace
            </label>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="vGreeting">Greeting</label>
                <input id="vGreeting" value={settings.greeting} onChange={(e) => patch("greeting", e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="vDisclosure">Recording disclosure</label>
                <input
                  id="vDisclosure"
                  value={settings.recording_disclosure}
                  onChange={(e) => patch("recording_disclosure", e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="vVoice">Voice</label>
                <input id="vVoice" value={settings.voice} onChange={(e) => patch("voice", e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="vLang">Language</label>
                <input id="vLang" value={settings.language} onChange={(e) => patch("language", e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="vTransfer">Transfer number (handoff)</label>
                <input
                  id="vTransfer"
                  value={settings.transfer_number ?? ""}
                  onChange={(e) => patch("transfer_number", e.target.value || null)}
                />
              </div>
              <div className="field">
                <label htmlFor="vMax">Max call seconds</label>
                <input
                  id="vMax"
                  type="number"
                  value={settings.max_call_seconds}
                  onChange={(e) => patch("max_call_seconds", Number(e.target.value))}
                />
              </div>
            </div>
            <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <input
                type="checkbox"
                checked={settings.require_consent}
                onChange={(e) => patch("require_consent", e.target.checked)}
              />
              Ask for recording consent before the call continues
            </label>
            <div>
              <button className="btn btn-primary" onClick={saveSettings} disabled={busy}>
                {busy ? "Saving…" : "Save settings"}
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Call logs</h2>
        {calls === null ? (
          <div className="skeleton" />
        ) : calls.length === 0 ? (
          <div className="empty">
            <h3>No calls yet</h3>
            <p>Calls appear once the LiveKit worker is connected to a phone number.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Caller</th>
                <th>Started</th>
                <th>Duration</th>
                <th>Outcome</th>
                <th>Consent</th>
              </tr>
            </thead>
            <tbody>
              {calls.map((c) => (
                <tr
                  key={c.id}
                  onClick={() => openCall(c.id)}
                  style={{ cursor: "pointer", fontWeight: detail?.id === c.id ? 600 : 400 }}
                >
                  <td>{c.from_number ?? "—"}</td>
                  <td className="secondary">{fmt(c.started_at)}</td>
                  <td className="secondary">{c.duration_seconds === null ? "—" : `${c.duration_seconds}s`}</td>
                  <td>
                    <span
                      className={
                        c.outcome === "booked" || c.outcome === "answered"
                          ? "badge badge-ok"
                          : c.outcome === "handoff"
                            ? "badge badge-warn"
                            : "badge"
                      }
                    >
                      {c.outcome}
                    </span>
                  </td>
                  <td className="secondary">{c.consent}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {detail ? (
        <div className="card">
          <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Transcript</h2>
          <div style={{ display: "grid", gap: 8 }}>
            {detail.transcript.map((t) => (
              <div
                key={t.id}
                className="card"
                style={{ padding: 12, background: t.role === "caller" ? "var(--bg)" : "var(--surface)" }}
              >
                <span className="badge">{t.role}</span>
                <p style={{ margin: "6px 0 0", whiteSpace: "pre-wrap" }}>{t.content}</p>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </>
  );
}
