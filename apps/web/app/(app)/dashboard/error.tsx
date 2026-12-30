"use client";

export default function DashboardError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="error-box" role="alert">
      <h2 style={{ margin: "0 0 6px", fontSize: 17 }}>This screen could not load</h2>
      <p className="secondary" style={{ margin: "0 0 12px" }}>
        {error.message || "Something went wrong while loading the dashboard."}
      </p>
      <button className="btn" onClick={reset}>
        Try again
      </button>
    </div>
  );
}
