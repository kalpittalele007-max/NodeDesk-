"use client";

import { useEffect, useState } from "react";
import { API_URL, API_URL_KEY, setApiUrl } from "@/lib/api";

/**
 * "Server settings" on the sign-in screens: where the NodeDesk API lives.
 * Saved in localStorage so a build hosted anywhere (Netlify, a LAN server…)
 * can point at any backend without rebuilding.
 */
export default function BackendUrlField() {
  const [value, setValue] = useState("");
  const [needsOne, setNeedsOne] = useState(false);

  useEffect(() => {
    const saved = window.localStorage.getItem(API_URL_KEY) ?? "";
    setValue(saved);
    setNeedsOne(!saved && !API_URL);
  }, []);

  function save(next: string) {
    let v = next.trim().replace(/\/+$/, "");
    if (v && !/^https?:\/\//i.test(v)) v = "https://" + v;
    setValue(v);
    setApiUrl(v || null);
  }

  return (
    <details style={{ marginTop: 14 }} open={needsOne}>
      <summary className="secondary" style={{ cursor: "pointer", fontSize: 13 }}>
        Server settings
      </summary>
      <div className="field" style={{ marginTop: 8 }}>
        <label htmlFor="backendUrl">Backend URL</label>
        <input
          id="backendUrl"
          inputMode="url"
          placeholder="https://your-api.example.com"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onBlur={(e) => save(e.target.value)}
        />
        <p className="muted" style={{ fontSize: 12, marginTop: 6 }}>
          {needsOne
            ? "This build has no backend configured — paste your NodeDesk API address here first."
            : "Leave empty to use the server this build was made for."}
        </p>
      </div>
    </details>
  );
}
