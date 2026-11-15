import { ReactNode, useCallback, useEffect, useState } from "react";
import { api, Network, Run } from "../api";
import { RunView } from "../App";
import { href } from "../router";
import { useShell } from "../Root";
import ArchivedNetworkView from "./ArchivedNetworkView";
import NetworkDesigner from "./NetworkDesigner";

type Load<T> = { state: "loading" } | { state: "error"; message: string; status?: number } | { state: "ready"; data: T };

/** Run an async loader on mount (and again on retry), ignoring results that arrive after the page was left. */
export function useLoad<T>(loader: () => Promise<T>, deps: unknown[]): [Load<T>, () => void] {
  const [load, setLoad] = useState<Load<T>>({ state: "loading" });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setLoad({ state: "loading" });
    loader().then((data) => live && setLoad({ state: "ready", data }),
      (e: Error & { status?: number }) => live && setLoad({ state: "error", message: e.message, status: e.status }));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return [load, useCallback(() => setTick((t) => t + 1), [])];
}

export function LoadGate<T>({ load, retry, what, children }: { load: Load<T>; retry: () => void; what: string; children: (data: T) => ReactNode }) {
  if (load.state === "loading") return <section className="card"><p className="muted" role="status">Loading {what}…</p></section>;
  if (load.state === "error") {
    return (
      <section className="card">
        <p className="error" role="alert">Could not load {what}: {load.message}</p>
        <div className="row">{load.status !== 404 && <button onClick={retry}>Retry</button>}<a href={href.networks()}>Back to networks</a></div>
      </section>
    );
  }
  return <>{children(load.data)}</>;
}

export const fmtDate = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const errorCount = (n: Network) => n.issues.filter((i) => i.severity === "error").length;
export const statusText = (n: Network) => (n.ready ? "Ready to simulate" : `Draft · ${errorCount(n)} to fix before it can run`);

// ------------------------------------------------------------------------------------------------- networks
export function NetworksPage() {
  const shell = useShell();
  const [load, retry] = useLoad(async () => ({ active: await api.networks(), archived: await api.networks("archived") }), []);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const sample = async () => {
    setBusy(true); setErr("");
    try { const n = await api.fromTemplate("four_tier"); shell.go(href.network(n.id)); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <LoadGate load={load} retry={retry} what="networks">
      {({ active, archived }) => (
        <section className="card">
          <div className="row">
            <h2>Networks</h2>
            <a className="btn primary" {...shell.linkProps(href.newNetwork())}>+ New network</a>
            <button onClick={sample} disabled={busy}>Start from the sample network</button>
          </div>
          {err && <p className="error" role="alert">{err}</p>}
          {active.length === 0 ? (
            <div className="empty">
              <h3>No networks yet</h3>
              <p className="muted">A network is the supply chain you simulate: suppliers, factories, warehouses, distributors and retailers joined by lanes.
                Build one from scratch, or start from the sample and change it.</p>
            </div>
          ) : (
            <div className="tablewrap"><table>
              <thead><tr><th>Name</th><th>Status</th><th>Nodes</th><th>Lanes</th><th>Runs</th><th>Last changed</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {active.map((n) => (
                  <tr key={n.id}>
                    <th scope="row"><a {...shell.linkProps(href.network(n.id))}>{n.name}</a></th>
                    <td><span className={n.ready ? "badge ok" : "badge draft"}>{statusText(n)}</span></td>
                    <td>{n.nodes.length}</td><td>{n.lanes.length}</td><td>{n.run_count}</td><td>{fmtDate(n.updated_at)}</td>
                    <td className="actions">
                      <a className="btn" {...shell.linkProps(href.network(n.id))} aria-label={`Edit ${n.name}`}>Edit</a>
                      {n.ready && <a className="btn" {...shell.linkProps(href.simulate(n.id))} aria-label={`Simulate ${n.name}`}>Simulate</a>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
          <p className="muted">
            {archived.length > 0
              ? <>{archived.length} archived network{archived.length === 1 ? "" : "s"} (read-only, with simulation history): <a {...shell.linkProps(href.archived())}>view archived networks</a>.</>
              : "Deleting a network that has simulation runs archives it instead, so its history is never lost."}
          </p>
        </section>
      )}
    </LoadGate>
  );
}

export function ArchivedPage() {
  const shell = useShell();
  const [load, retry] = useLoad(() => api.networks("archived"), []);
  return (
    <LoadGate load={load} retry={retry} what="archived networks">
      {(list) => (
        <section className="card">
          <div className="row"><h2>Archived networks</h2><a className="btn" {...shell.linkProps(href.networks())}>Back to networks</a></div>
          <p className="muted">A network with simulation history is archived instead of deleted. Archived networks are read-only and cannot be simulated,
            but every run, event feed, decision trace and comparison stays available exactly as it was.</p>
          {list.length === 0 ? (
            <div className="empty"><h3>Nothing archived</h3><p className="muted">Networks appear here when you delete a network that has simulation runs.</p></div>
          ) : (
            <div className="tablewrap"><table>
              <thead><tr><th>Name</th><th>Archived</th><th>Runs</th><th>Scenarios</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {list.map((n) => (
                  <tr key={n.id}>
                    <th scope="row"><a {...shell.linkProps(href.network(n.id))}>{n.name}</a></th>
                    <td>{n.archived_at ? fmtDate(n.archived_at) : "—"}</td><td>{n.run_count}</td><td>{n.scenario_count}</td>
                    <td className="actions"><a className="btn" {...shell.linkProps(href.network(n.id))} aria-label={`Open history of ${n.name}`}>Open history</a></td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </section>
      )}
    </LoadGate>
  );
}

// ------------------------------------------------------------------------------------------------- one network
export function NetworkPage({ id }: { id: number | null }) {
  const [load, retry] = useLoad(() => (id === null ? Promise.resolve(null) : api.network(id)), [id]);
  return (
    <LoadGate load={load} retry={retry} what="the network">
      {(n) => (n && n.archived ? <ArchivedNetworkView network={n} /> : <NetworkDesigner initial={n} />)}
    </LoadGate>
  );
}

// ------------------------------------------------------------------------------------------------- one run (works for archived networks)
export function RunPage({ id }: { id: number }) {
  const shell = useShell();
  const [load, retry] = useLoad<Run>(() => api.run(id), [id]);
  return (
    <LoadGate load={load} retry={retry} what={`run #${id}`}>
      {(run) => {
        const snap = run.network;
        const nid = snap?.network_id;
        return (
          <>
            <p className="crumbs">
              {nid != null && <a {...shell.linkProps(href.network(nid))}>← {snap!.name}</a>}
              {nid == null && <a {...shell.linkProps(href.simulate())}>← Simulate</a>}
            </p>
            {snap
              ? <RunView run={run} scenario={snap.scenario} net={snap} />
              : <section className="card"><p className="warn" role="status">Run #{run.id} has no stored network snapshot, so its network cannot be shown.</p></section>}
          </>
        );
      }}
    </LoadGate>
  );
}
