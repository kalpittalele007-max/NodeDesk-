export default function DashboardLoading() {
  return (
    <>
      <div className="page-head">
        <div>
          <div className="skeleton" style={{ width: 260, height: 28 }} />
        </div>
      </div>
      <div className="kpi-grid">
        {[0, 1, 2, 3].map((i) => (
          <div className="card" key={i}>
            <div className="skeleton" style={{ width: "55%" }} />
            <div className="skeleton" style={{ width: "35%", height: 28, marginTop: 10 }} />
          </div>
        ))}
      </div>
      <div className="card">
        <div className="skeleton" style={{ width: "40%" }} />
        <div className="skeleton" style={{ width: "100%", marginTop: 14 }} />
        <div className="skeleton" style={{ width: "100%", marginTop: 10 }} />
      </div>
    </>
  );
}
