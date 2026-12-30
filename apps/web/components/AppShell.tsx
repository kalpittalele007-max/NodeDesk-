"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { apiFetch, getToken, setToken, type Me } from "@/lib/api";

type NavEntry = { href: string; label: string; phase: number; ready?: boolean };

const NAV: NavEntry[] = [
  { href: "/dashboard", label: "Agency Command Center", phase: 1, ready: true },
  { href: "/workspaces", label: "Client Workspaces", phase: 1, ready: true },
  { href: "/approvals", label: "Approval Queue", phase: 2, ready: true },
  { href: "/inbox", label: "Unified Inbox", phase: 2, ready: true },
  { href: "/invoices", label: "Invoices & Documents", phase: 3, ready: true },
  { href: "/leads", label: "Leads & Appointments", phase: 5, ready: true },
  { href: "/support", label: "Support & Knowledge Base", phase: 4, ready: true },
  { href: "/monitor", label: "Monitor & Alerts", phase: 6, ready: true },
  { href: "/voice", label: "Voice Receptionist", phase: 7, ready: true },
  { href: "/business-brain", label: "Business Brain", phase: 2, ready: true },
  { href: "/workflow-builder", label: "Workflow Builder", phase: 9, ready: true },
  { href: "/simulator", label: "Workflow Simulator", phase: 9, ready: true },
  { href: "/exceptions", label: "Exception Intelligence", phase: 2, ready: true },
  { href: "/performance", label: "Performance & ROI", phase: 8, ready: true },
  { href: "/integrations", label: "Integrations", phase: 2, ready: true },
  { href: "/settings", label: "Settings & Usage", phase: 10, ready: true },
];

export default function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    apiFetch<Me>("/auth/me")
      .then(setMe)
      .catch((err: unknown) => {
        if (err instanceof Error && err.message === "Not authenticated") {
          setToken(null);
          router.replace("/login");
          return;
        }
        setError(err instanceof Error ? err.message : "Could not load your account");
      });
  }, [router]);

  function signOut() {
    setToken(null);
    router.replace("/login");
  }

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">
            N<span className="brand-dot" />
          </span>
          NodeDesk
        </div>

        <nav className="nav" aria-label="Primary">
          <div className="nav-section">Workspace</div>
          {NAV.map((entry) =>
            entry.ready ? (
              <Link
                key={entry.href}
                href={entry.href}
                className={`nav-item${pathname === entry.href ? " active" : ""}`}
              >
                {entry.label}
              </Link>
            ) : (
              <span key={entry.href} className="nav-item disabled" title="Ships in a later phase">
                {entry.label}
                <span className="badge">Phase {entry.phase}</span>
              </span>
            ),
          )}
        </nav>

        <div style={{ marginTop: "auto" }}>
          <button className="btn" style={{ width: "100%" }} onClick={signOut}>
            Sign out
          </button>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <label className="secondary" htmlFor="workspace-switch" style={{ fontSize: 13 }}>
            Organisation
          </label>
          <select id="workspace-switch" defaultValue="" aria-label="Switch organisation">
            <option value="">{me?.memberships?.[0]?.organization_name ?? "No organisation yet"}</option>
            {me?.memberships?.slice(1).map((m) => (
              <option key={m.organization_id} value={m.organization_id}>
                {m.organization_name}
              </option>
            ))}
          </select>

          <input type="search" placeholder="Search — Phase 2" aria-label="Global search" disabled />

          <span className="topbar-spacer" />

          <span className="badge badge-ok" title="Processing queue health">
            Jobs: not configured yet
          </span>
          <span className="badge" title="AI usage this month">
            Usage: —
          </span>
          <span className="badge badge-accent" title={me?.user.email ?? ""}>
            {me?.user.full_name || me?.user.email || "…"}
          </span>
        </header>

        <main className="content">
          {error ? (
            <div className="error-box" role="alert" style={{ marginBottom: 16 }}>
              {error}
            </div>
          ) : null}
          {children}
        </main>
      </div>
    </div>
  );
}
