"use client";

import { useCallback, useEffect, useState } from "react";
import {
  apiFetch,
  type Appointment,
  type Availability,
  type Lead,
  type LeadConversation,
  type LeadMessage,
  type LeadReply,
  type WhatsAppMessage,
} from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

function fmt(iso: string | null | undefined) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

export default function LeadsPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [leads, setLeads] = useState<Lead[] | null>(null);
  const [appointments, setAppointments] = useState<Appointment[] | null>(null);
  const [availability, setAvailability] = useState<Availability | null>(null);
  const [conversations, setConversations] = useState<LeadConversation[] | null>(null);
  const [waMessages, setWaMessages] = useState<WhatsAppMessage[] | null>(null);

  const [activeConversation, setActiveConversation] = useState<string | null>(null);
  const [activeMessages, setActiveMessages] = useState<LeadMessage[]>([]);
  const [chatMessage, setChatMessage] = useState("");
  const [newLeadMessage, setNewLeadMessage] = useState("");
  const [newLeadPhone, setNewLeadPhone] = useState("");

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const loadAll = useCallback(async (id: string) => {
    try {
      const [l, a, av, c, w] = await Promise.all([
        apiFetch<Lead[]>(`/workspaces/${id}/leads`),
        apiFetch<Appointment[]>(`/workspaces/${id}/appointments`),
        apiFetch<Availability>(`/workspaces/${id}/availability?limit=6`),
        apiFetch<LeadConversation[]>(`/workspaces/${id}/lead-conversations`),
        apiFetch<WhatsAppMessage[]>(`/workspaces/${id}/whatsapp/messages?limit=20`),
      ]);
      setLeads(l);
      setAppointments(a);
      setAvailability(av);
      setConversations(c);
      setWaMessages(w);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the leads data");
    }
  }, []);

  useEffect(() => {
    if (wsId) loadAll(wsId);
  }, [wsId, loadAll]);

  async function openConversation(id: string) {
    setError(null);
    try {
      const detail = await apiFetch<LeadConversation & { messages: LeadMessage[] }>(`/lead-conversations/${id}`);
      setActiveConversation(id);
      setActiveMessages(detail.messages);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open the conversation");
    }
  }

  async function sendWidgetMessage() {
    const text = activeConversation ? chatMessage : newLeadMessage;
    if (!text.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const reply = await apiFetch<LeadReply>(`/workspaces/${wsId}/leads/message`, {
        method: "POST",
        body: JSON.stringify({
          message: text.trim(),
          conversation_id: activeConversation,
          phone: activeConversation ? null : newLeadPhone.trim() || null,
        }),
      });
      setChatMessage("");
      setNewLeadMessage("");
      setActiveConversation(reply.conversation.id);
      await loadAll(wsId);
      await openConversation(reply.conversation.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not send the message");
    } finally {
      setBusy(false);
    }
  }

  async function cancelAppointment(id: string) {
    setError(null);
    try {
      await apiFetch(`/appointments/${id}/cancel`, { method: "POST" });
      await loadAll(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel the appointment");
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Leads &amp; Appointments</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            The qualifier captures details, scores leads against your criteria, offers real slots and books — or escalates.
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
        <h2 style={{ margin: "0 0 6px", fontSize: 17 }}>Availability</h2>
        <p className="muted" style={{ margin: "0 0 10px", fontSize: 13 }}>
          {availability ? `Timezone ${availability.timezone} · next open slots from the calendar` : "Loading…"}
        </p>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {availability?.slots.map((slot) => (
            <span key={slot} className="badge">
              {fmt(slot)}
            </span>
          ))}
          {availability && availability.slots.length === 0 ? (
            <span className="muted">No slots available — check working hours and holidays.</span>
          ) : null}
        </div>
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Leads</h2>
        {leads === null ? (
          <div className="skeleton" />
        ) : leads.length === 0 ? (
          <div className="empty">
            <h3>No leads yet</h3>
            <p>Start a conversation below to try the qualifier.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Lead</th>
                <th>Channel</th>
                <th>Intent</th>
                <th>Score</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {leads.map((lead) => (
                <tr key={lead.id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{lead.name ?? lead.phone ?? lead.email ?? "—"}</div>
                    <div className="muted" style={{ fontSize: 12 }}>{lead.phone}</div>
                  </td>
                  <td className="secondary">{lead.channel}</td>
                  <td className="secondary">{lead.intent ?? "—"}</td>
                  <td>{lead.score}</td>
                  <td>
                    <span
                      className={
                        lead.status === "booked" || lead.status === "qualified"
                          ? "badge badge-ok"
                          : lead.status === "escalated"
                            ? "badge badge-error"
                            : "badge badge-warn"
                      }
                    >
                      {lead.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Lead conversations (website chat)</h2>

        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
          <div className="field" style={{ flex: "1 1 260px" }}>
            <label htmlFor="leadPhone">Phone (new conversation)</label>
            <input id="leadPhone" value={newLeadPhone} onChange={(e) => setNewLeadPhone(e.target.value)} placeholder="9876543210" />
          </div>
          <div className="field" style={{ flex: "2 1 320px" }}>
            <label htmlFor="leadMsg">First message</label>
            <input
              id="leadMsg"
              value={newLeadMessage}
              onChange={(e) => setNewLeadMessage(e.target.value)}
              placeholder="Hi, I want to book a consultation"
            />
          </div>
          <button className="btn btn-primary" onClick={sendWidgetMessage} disabled={busy || !wsId} style={{ alignSelf: "flex-end" }}>
            Start
          </button>
        </div>

        {conversations === null ? (
          <div className="skeleton" />
        ) : conversations.length === 0 ? (
          <div className="empty">
            <p>No conversations yet.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Conversation</th>
                <th>Channel</th>
                <th>Status</th>
                <th>Offered slots</th>
              </tr>
            </thead>
            <tbody>
              {conversations.map((c) => (
                <tr
                  key={c.id}
                  onClick={() => openConversation(c.id)}
                  style={{ cursor: "pointer", fontWeight: activeConversation === c.id ? 600 : 400 }}
                >
                  <td>{c.id.slice(0, 8)}</td>
                  <td className="secondary">{c.channel}</td>
                  <td>
                    <span className={c.status === "booked" ? "badge badge-ok" : "badge"}>{c.status}</span>
                  </td>
                  <td className="secondary">{c.offered_slots.length}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {activeConversation ? (
          <div style={{ marginTop: 16 }}>
            <div style={{ display: "grid", gap: 8, marginBottom: 12 }}>
              {activeMessages.map((m) => (
                <div
                  key={m.id}
                  className="card"
                  style={{ padding: 12, background: m.role === "lead" ? "var(--bg)" : "var(--surface)" }}
                >
                  <span className="badge">{m.role}</span>
                  <p style={{ margin: "6px 0 0", whiteSpace: "pre-wrap" }}>{m.content}</p>
                </div>
              ))}
            </div>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <div className="field" style={{ flex: "1 1 320px" }}>
                <label htmlFor="chatMsg">Continue as the lead</label>
                <input id="chatMsg" value={chatMessage} onChange={(e) => setChatMessage(e.target.value)} />
              </div>
              <button className="btn btn-primary" onClick={sendWidgetMessage} disabled={busy} style={{ alignSelf: "flex-end" }}>
                Send
              </button>
            </div>
          </div>
        ) : null}
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Appointments</h2>
        {appointments === null ? (
          <div className="skeleton" />
        ) : appointments.length === 0 ? (
          <div className="empty">
            <h3>No appointments booked</h3>
            <p>When a qualified lead picks a slot, the appointment appears here.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>When</th>
                <th>Contact</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {appointments.map((a) => (
                <tr key={a.id}>
                  <td>{fmt(a.starts_at)}</td>
                  <td className="secondary">{a.contact_name ?? a.contact_phone ?? "—"}</td>
                  <td>
                    <span className={a.status === "scheduled" || a.status === "confirmed" ? "badge badge-ok" : "badge"}>
                      {a.status}
                    </span>
                  </td>
                  <td>
                    {a.status !== "cancelled" ? (
                      <button className="btn" onClick={() => cancelAppointment(a.id)}>
                        Cancel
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

      <div className="card">
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>WhatsApp messages</h2>
        {waMessages === null ? (
          <div className="skeleton" />
        ) : waMessages.length === 0 ? (
          <div className="empty">
            <h3>No WhatsApp messages</h3>
            <p>Messages appear once the Meta webhook is connected to a workspace number.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Phone</th>
                <th>Direction</th>
                <th>Body</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {waMessages.map((m) => (
                <tr key={m.id}>
                  <td className="secondary">{m.phone}</td>
                  <td>{m.direction}</td>
                  <td style={{ maxWidth: 360 }}>{m.body ?? m.template_name ?? "—"}</td>
                  <td>
                    <span
                      className={
                        m.status === "failed" ? "badge badge-error" : m.status === "sent" || m.status === "delivered" || m.status === "read" ? "badge badge-ok" : "badge"
                      }
                    >
                      {m.status}
                    </span>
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
