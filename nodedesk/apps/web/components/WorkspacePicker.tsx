"use client";

import { useEffect, useState } from "react";
import { apiFetch, type Organization, type Workspace } from "@/lib/api";

export function useWorkspaceList() {
  const [workspaces, setWorkspaces] = useState<Workspace[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const orgs = await apiFetch<Organization[]>("/organizations");
        const nested = await Promise.all(
          orgs.map((org) => apiFetch<Workspace[]>(`/organizations/${org.id}/workspaces`)),
        );
        if (!cancelled) setWorkspaces(nested.flat());
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load workspaces");
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, []);

  return { workspaces, error };
}

export function WorkspaceSelect({
  workspaces,
  value,
  onChange,
}: {
  workspaces: Workspace[] | null;
  value: string;
  onChange: (id: string) => void;
}) {
  if (!workspaces || workspaces.length === 0) {
    return <span className="muted">No client workspaces yet.</span>;
  }
  return (
    <label className="secondary" style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
      Client workspace
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {workspaces.map((w) => (
          <option key={w.id} value={w.id}>
            {w.name}
          </option>
        ))}
      </select>
    </label>
  );
}
