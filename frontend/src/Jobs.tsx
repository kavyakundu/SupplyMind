import { Job, JobStatus } from "./api";

/** How often the page asks the server for the state of unfinished jobs (tests lower it). */
export const jobPolling = { ms: 1000 };

export const isActive = (j: Job) => j.status === "queued" || j.status === "running";

const LABEL: Record<JobStatus, string> = { queued: "Queued", running: "Running", completed: "Completed", failed: "Failed", cancelled: "Cancelled" };
const BADGE: Record<JobStatus, string> = { queued: "draft", running: "draft", completed: "ok", failed: "bad", cancelled: "archived" };

function when(t: string | null): string {
  return t ? new Date(t + (/[zZ]|[+-]\d\d:\d\d$/.test(t) ? "" : "Z")).toLocaleString() : "—";
}

export function JobsCard({ jobs, refreshError, onCancel, onRetry, onOpen, runIds }: {
  jobs: Job[]; refreshError: string; onCancel: (j: Job) => void; onRetry: (j: Job) => void; onOpen: (runId: number) => void; runIds: Set<number>;
}) {
  return (
    <section className="card" aria-label="Background jobs">
      <h2>Background jobs</h2>
      <p className="muted">Runs are executed by the server in the background: you can leave this page and come back, the jobs keep going.</p>
      {refreshError && <p className="warn" role="status">Could not refresh job status ({refreshError}). Trying again…</p>}
      <div className="tablewrap"><table>
        <thead><tr><th>Job</th><th>Scenario</th><th>Engine</th><th>Status</th><th>Progress</th><th>Submitted</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {jobs.map((j) => (
            <tr key={j.id}>
              <td>#{j.id}{j.retry_of ? <span className="muted"> (retry of #{j.retry_of})</span> : null}</td>
              <td>{j.scenario_name ?? `scenario ${j.scenario_id}`}</td>
              <td>{j.engine}</td>
              <td>
                <span className={`badge ${BADGE[j.status]}`}>{LABEL[j.status]}</span>
                {j.status === "running" && j.cancel_requested && <span className="muted"> cancelling…</span>}
                {j.error && (j.status === "failed" || j.status === "cancelled") && (
                  <div className={j.status === "failed" ? "error-text" : "muted"} role="status">
                    {j.status === "failed" ? `Job #${j.id} failed: ` : ""}{j.error.message}{j.error.error_id ? ` (reference ${j.error.error_id})` : ""}
                  </div>
                )}
              </td>
              <td>
                {j.status === "queued" ? <span className="muted">waiting to start</span> : (
                  <><progress aria-label={`Job ${j.id} progress`} value={j.progress.day} max={Math.max(1, j.progress.total)} />{" "}
                    <span className="muted">day {j.progress.day} of {j.progress.total}</span></>
                )}
              </td>
              <td>{when(j.created_at)}</td>
              <td>
                {isActive(j) && <button className="ghost" onClick={() => onCancel(j)} disabled={j.cancel_requested}>Cancel job {j.id}</button>}
                {(j.status === "failed" || j.status === "cancelled") && <button className="ghost" onClick={() => onRetry(j)}>Retry job {j.id}</button>}
                {j.status === "completed" && j.run_id != null && (
                  <button className="ghost" onClick={() => onOpen(j.run_id!)} disabled={!runIds.has(j.run_id)}>Open run #{j.run_id}</button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table></div>
    </section>
  );
}
