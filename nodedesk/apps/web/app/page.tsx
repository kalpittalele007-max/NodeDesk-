import Link from "next/link";

export default function LandingPage() {
  return (
    <main className="landing">
      <div className="brand" style={{ padding: 0, marginBottom: 40 }}>
        <span className="brand-mark">
          N<span className="brand-dot" />
        </span>
        NodeDesk
      </div>

      <h1>The AI Operations OS for Agencies.</h1>
      <p className="lede">
        Manage every client&apos;s AI operations from one platform. Deploy intelligent workflows,
        supervise AI actions, resolve exceptions and measure actual business outcomes.
      </p>

      <div className="cta">
        <Link className="btn btn-primary" href="/signup">
          Create your agency account
        </Link>
        <Link className="btn" href="/login">
          Sign in
        </Link>
      </div>

      <div className="kpi-grid" style={{ marginTop: 56 }}>
        <div className="card">
          <div className="kpi-label">Shared intelligence</div>
          <p className="secondary" style={{ margin: "8px 0 0" }}>
            One verified business knowledge layer that every authorised module reads from.
          </p>
        </div>
        <div className="card">
          <div className="kpi-label">Controlled execution</div>
          <p className="secondary" style={{ margin: "8px 0 0" }}>
            Human approvals, permissions, risk controls, execution tracking and recovery.
          </p>
        </div>
        <div className="card">
          <div className="kpi-label">Agency intelligence</div>
          <p className="secondary" style={{ margin: "8px 0 0" }}>
            Portfolio-level visibility into client performance, operating costs and automation health.
          </p>
        </div>
      </div>

      <p className="muted" style={{ marginTop: 48, fontSize: 13 }}>
        Phase 1 build — accounts, organisations and client workspaces are live. The five AI modules
        ship in later phases and are marked as such inside the app.
      </p>
    </main>
  );
}
