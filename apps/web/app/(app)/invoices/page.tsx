"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, getApiUrl, getToken, type Invoice, type InvoiceLine } from "@/lib/api";
import { useWorkspaceList, WorkspaceSelect } from "@/components/WorkspacePicker";

type FormState = {
  vendor_name: string;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  currency: string;
  subtotal: string;
  tax_total: string;
  total: string;
  cgst: string;
  sgst: string;
  igst: string;
  gstin: string;
};

type LineForm = {
  description: string;
  hsn_sac: string;
  quantity: string;
  unit_price: string;
  tax_rate: string;
  line_total: string;
};

function toForm(inv: Invoice): FormState {
  return {
    vendor_name: inv.vendor_name ?? "",
    invoice_number: inv.invoice_number ?? "",
    invoice_date: inv.invoice_date ?? "",
    due_date: inv.due_date ?? "",
    currency: inv.currency ?? "",
    subtotal: inv.subtotal === null ? "" : String(inv.subtotal),
    tax_total: inv.tax_total === null ? "" : String(inv.tax_total),
    total: inv.total === null ? "" : String(inv.total),
    cgst: inv.cgst === null ? "" : String(inv.cgst),
    sgst: inv.sgst === null ? "" : String(inv.sgst),
    igst: inv.igst === null ? "" : String(inv.igst),
    gstin: inv.gstin ?? "",
  };
}

function toLines(lines: InvoiceLine[]): LineForm[] {
  return lines.map((l) => ({
    description: l.description ?? "",
    hsn_sac: l.hsn_sac ?? "",
    quantity: l.quantity === null ? "" : String(l.quantity),
    unit_price: l.unit_price === null ? "" : String(l.unit_price),
    tax_rate: l.tax_rate === null ? "" : String(l.tax_rate),
    line_total: l.line_total === null ? "" : String(l.line_total),
  }));
}

const numOrNull = (v: string) => (v.trim() === "" ? null : Number(v));

export default function InvoicesPage() {
  const { workspaces } = useWorkspaceList();
  const [wsId, setWsId] = useState("");
  const [invoices, setInvoices] = useState<Invoice[] | null>(null);
  const [selected, setSelected] = useState<Invoice | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [lineForms, setLineForms] = useState<LineForm[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!wsId && workspaces && workspaces.length > 0) setWsId(workspaces[0].id);
  }, [workspaces, wsId]);

  const loadList = useCallback(async (id: string) => {
    try {
      setInvoices(await apiFetch<Invoice[]>(`/workspaces/${id}/invoices`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load invoices");
    }
  }, []);

  useEffect(() => {
    if (wsId) loadList(wsId);
  }, [wsId, loadList]);

  const openInvoice = useCallback(async (id: string) => {
    setError(null);
    try {
      const inv = await apiFetch<Invoice>(`/invoices/${id}`);
      setSelected(inv);
      setForm(toForm(inv));
      setLineForms(toLines(inv.lines));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open the invoice");
    }
  }, []);

  async function uploadAndExtract() {
    const file = fileRef.current?.files?.[0];
    if (!file || !wsId) return;
    setBusy(true);
    setError(null);
    try {
      const body = new FormData();
      body.append("file", file);
      const token = getToken();
      const res = await fetch(`${getApiUrl()}/workspaces/${wsId}/documents`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        body,
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => ({ detail: "Upload failed" }));
        throw new Error(detail.detail ?? "Upload failed");
      }
      const doc = (await res.json()) as { id: string };
      const inv = await apiFetch<Invoice>(`/documents/${doc.id}/extract`, { method: "POST" });
      setSelected(inv);
      setForm(toForm(inv));
      setLineForms(toLines(inv.lines));
      await loadList(wsId);
      if (fileRef.current) fileRef.current.value = "";
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload or extraction failed");
    } finally {
      setBusy(false);
    }
  }

  async function saveEdits() {
    if (!selected || !form) return;
    setBusy(true);
    setError(null);
    try {
      const inv = await apiFetch<Invoice>(`/invoices/${selected.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          ...form,
          subtotal: numOrNull(form.subtotal),
          tax_total: numOrNull(form.tax_total),
          total: numOrNull(form.total),
          cgst: numOrNull(form.cgst),
          sgst: numOrNull(form.sgst),
          igst: numOrNull(form.igst),
          lines: lineForms.map((l) => ({
            description: l.description || null,
            hsn_sac: l.hsn_sac || null,
            quantity: numOrNull(l.quantity),
            unit_price: numOrNull(l.unit_price),
            tax_rate: numOrNull(l.tax_rate),
            line_total: numOrNull(l.line_total),
          })),
        }),
      });
      setSelected(inv);
      setForm(toForm(inv));
      setLineForms(toLines(inv.lines));
      await loadList(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the changes");
    } finally {
      setBusy(false);
    }
  }

  async function act(path: string) {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      const inv = await apiFetch<Invoice>(`/invoices/${selected.id}/${path}`, { method: "POST" });
      setSelected(inv);
      await loadList(wsId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  async function downloadCsv() {
    if (!wsId) return;
    const token = getToken();
    const res = await fetch(`${getApiUrl()}/workspaces/${wsId}/invoices/export.csv`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) {
      setError("Export failed");
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "nodedesk-invoices.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  function updateField<K extends keyof FormState>(key: K, value: string) {
    setForm((f) => (f ? { ...f, [key]: value } : f));
  }

  function updateLine(index: number, key: keyof LineForm, value: string) {
    setLineForms((rows) => rows.map((r, i) => (i === index ? { ...r, [key]: value } : r)));
  }

  const docUrl = selected?.document_url ? `${getApiUrl()}${selected.document_url}` : null;
  const isImage = selected?.document?.content_type?.startsWith("image/");

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Invoices &amp; Documents</h1>
          <p className="secondary" style={{ margin: "4px 0 0" }}>
            Upload an invoice, let the model read it, then check every number — arithmetic is verified in code, not by the AI.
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
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Upload &amp; extract</h2>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <input ref={fileRef} type="file" accept="application/pdf,image/png,image/jpeg,image/webp" />
          <button className="btn btn-primary" onClick={uploadAndExtract} disabled={busy || !wsId}>
            {busy ? "Working…" : "Upload & extract"}
          </button>
          <button className="btn" onClick={downloadCsv} disabled={!wsId}>
            Export validated (CSV)
          </button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <h2 style={{ margin: "0 0 10px", fontSize: 17 }}>Processed invoices</h2>
        {invoices === null ? (
          <div style={{ display: "grid", gap: 10 }}>
            <div className="skeleton" />
            <div className="skeleton" />
          </div>
        ) : invoices.length === 0 ? (
          <div className="empty">
            <h3>No invoices yet</h3>
            <p>Upload a PDF or a photo above to start.</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Invoice</th>
                <th>Vendor</th>
                <th>Total</th>
                <th>Validation</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {invoices.map((inv) => (
                <tr
                  key={inv.id}
                  onClick={() => openInvoice(inv.id)}
                  style={{ cursor: "pointer", fontWeight: selected?.id === inv.id ? 600 : 400 }}
                >
                  <td>{inv.invoice_number ?? "—"}</td>
                  <td className="secondary">{inv.vendor_name ?? "—"}</td>
                  <td>{inv.total === null ? "—" : `${inv.currency ?? ""} ${inv.total}`}</td>
                  <td>
                    <span className={inv.validation_status === "passed" ? "badge badge-ok" : "badge badge-warn"}>
                      {inv.validation_status}
                    </span>
                  </td>
                  <td>
                    <span
                      className={
                        inv.status === "validated"
                          ? "badge badge-ok"
                          : inv.status === "rejected"
                            ? "badge badge-error"
                            : "badge badge-warn"
                      }
                    >
                      {inv.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {selected && form ? (
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap", marginBottom: 14 }}>
            <div>
              <h2 style={{ margin: 0, fontSize: 18 }}>
                Review: {selected.invoice_number ?? selected.document?.filename ?? "invoice"}
              </h2>
              <p className="muted" style={{ margin: "4px 0 0", fontSize: 13 }}>
                {selected.document?.filename} · {selected.validation_status} · {selected.status}
              </p>
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button className="btn" onClick={saveEdits} disabled={busy}>
                Save changes
              </button>
              <button className="btn btn-primary" onClick={() => act("validate")} disabled={busy}>
                Validate
              </button>
              <button className="btn" onClick={() => act("reject")} disabled={busy}>
                Reject
              </button>
            </div>
          </div>

          <div className="review-grid">
            <div className="review-doc">
              {docUrl ? (
                isImage ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={docUrl} alt={selected.document?.filename ?? "source document"} />
                ) : (
                  <iframe src={docUrl} title={selected.document?.filename ?? "source document"} />
                )
              ) : (
                <div className="empty">
                  <p>No source document attached.</p>
                </div>
              )}
            </div>

            <div>
              <div className="form-grid">
                {(
                  [
                    ["vendor_name", "Vendor"],
                    ["invoice_number", "Invoice number"],
                    ["invoice_date", "Invoice date"],
                    ["due_date", "Due date"],
                    ["currency", "Currency"],
                    ["gstin", "GSTIN"],
                    ["subtotal", "Subtotal"],
                    ["tax_total", "Tax total"],
                    ["total", "Total"],
                    ["cgst", "CGST"],
                    ["sgst", "SGST"],
                    ["igst", "IGST"],
                  ] as [keyof FormState, string][]
                ).map(([key, label]) => (
                  <div className="field" key={key}>
                    <label htmlFor={`f-${key}`}>{label}</label>
                    <input
                      id={`f-${key}`}
                      value={form[key]}
                      onChange={(e) => updateField(key, e.target.value)}
                    />
                  </div>
                ))}
              </div>

              <h3 style={{ margin: "18px 0 8px", fontSize: 15 }}>Validation</h3>
              <div className="check-list">
                {selected.validation.map((check) => (
                  <div key={check.code} className="check">
                    <span className={check.ok ? "check-ok" : "check-bad"}>{check.ok ? "✓" : "✕"}</span>
                    <span className="secondary">{check.message}</span>
                  </div>
                ))}
              </div>

              <h3 style={{ margin: "18px 0 8px", fontSize: 15 }}>Line items</h3>
              <table className="table">
                <thead>
                  <tr>
                    <th>Description</th>
                    <th>Qty</th>
                    <th>Unit price</th>
                    <th>Line total</th>
                  </tr>
                </thead>
                <tbody>
                  {lineForms.map((line, i) => (
                    <tr key={i}>
                      <td>
                        <input value={line.description} onChange={(e) => updateLine(i, "description", e.target.value)} />
                      </td>
                      <td>
                        <input value={line.quantity} onChange={(e) => updateLine(i, "quantity", e.target.value)} style={{ width: 64 }} />
                      </td>
                      <td>
                        <input value={line.unit_price} onChange={(e) => updateLine(i, "unit_price", e.target.value)} style={{ width: 80 }} />
                      </td>
                      <td>
                        <input value={line.line_total} onChange={(e) => updateLine(i, "line_total", e.target.value)} style={{ width: 80 }} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}
