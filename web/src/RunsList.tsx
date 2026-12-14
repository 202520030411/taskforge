import { useEffect, useState } from "react";
import { listRuns } from "./api";
import type { RunSummary } from "./types";

// GET /api/runs as a table: state, steps per status, reviews the run waits for, money spent.
export default function RunsList() {
  const [runs, setRuns] = useState<RunSummary[] | null>(null); // null until the first answer
  const [error, setError] = useState<string | null>(null);

  function load() {
    setError(null);
    listRuns()
      .then(setRuns)
      .catch((e: Error) => setError(e.message));
  }

  useEffect(load, []); // once, when the view opens

  if (error) {
    return (
      <div className="panel error">
        Could not load runs: {error} <button onClick={load}>Retry</button>
      </div>
    );
  }
  if (runs === null) return <p className="muted">Loading runs...</p>;

  return (
    <>
      <h1>Runs</h1>
      {runs.length === 0 && <div className="panel muted">No runs yet.</div>}
      {runs.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Run</th>
              <th>Status</th>
              <th>Steps</th>
              <th className="num">Waiting reviews</th>
              <th className="num">Spent / budget</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.run_id}>
                <td className="mono">{run.run_id}</td>
                <td>
                  <span className={`badge ${run.status}`}>{run.finished ? "FINISHED" : run.status}</span>
                  {run.blocked_paid_steps > 0 && (
                    <div className="muted">{run.blocked_paid_steps} paid step(s) wait for approval</div>
                  )}
                </td>
                <td>
                  {Object.entries(run.counts)
                    .map(([status, n]) => `${status} ${n}`)
                    .join(" · ")}
                </td>
                <td className="num">{run.waiting_on_signals.filter((s) => s.startsWith("review:")).length}</td>
                <td className="num">
                  ${run.spent_usd.toFixed(2)} / ${run.budget_usd.toFixed(2)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p>
        <button className="plain" onClick={load}>
          Refresh
        </button>
      </p>
    </>
  );
}
