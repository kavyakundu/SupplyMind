import { useState } from "react";
import { api, CompareResult, Network } from "../api";
import { RunRec, RunsCard } from "../App";
import Graph from "../Graph";
import { href } from "../router";
import { useShell } from "../Root";
import { TYPE_LABEL, isNodeType } from "../network";
import { fmtDate, LoadGate, useLoad } from "./pages";

/** Read-only view of an archived network: its structure as it was, and its complete simulation history. */
export default function ArchivedNetworkView({ network: n }: { network: Network }) {
  const shell = useShell();
  const [load, retry] = useLoad(() => api.networkRuns(n.id), [n.id]);
  const [picked, setPicked] = useState<number[]>([]);
  const [compare, setCompare] = useState<CompareResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const toggle = (id: number) => { setCompare(null); setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id])); };
  const doCompare = async () => {
    setBusy(true); setErr(""); setCompare(null);
    try { setCompare(await api.compare(picked)); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <>
      <p className="crumbs"><a {...shell.linkProps(href.archived())}>← Archived networks</a></p>
      <section className="card">
        <div className="row"><h2>{n.name}</h2><span className="badge archived">Archived</span></div>
        <p className="banner" role="status">
          This network was archived{n.archived_at ? ` on ${fmtDate(n.archived_at)}` : ""}. It is read-only: it cannot be edited or simulated.
          Its {n.run_count} simulation run{n.run_count === 1 ? "" : "s"} below are unchanged and remain available.
        </p>
        {n.description && <p className="muted">{n.description}</p>}
        <Graph nodes={n.nodes} lanes={n.lanes} />
        <details>
          <summary>Structure as a table ({n.nodes.length} nodes, {n.lanes.length} lanes)</summary>
          <div className="tablewrap"><table>
            <caption className="sr-only">Nodes of {n.name}</caption>
            <thead><tr><th>Key</th><th>Name</th><th>Type</th></tr></thead>
            <tbody>{n.nodes.map((x) => <tr key={x.key}><th scope="row">{x.key}</th><td>{x.name}</td><td>{isNodeType(x.type) ? TYPE_LABEL[x.type] : x.type}</td></tr>)}</tbody>
          </table></div>
          <div className="tablewrap"><table>
            <caption className="sr-only">Lanes of {n.name}</caption>
            <thead><tr><th>Connection</th><th>Lead time</th><th>Cost</th><th>Capacity</th></tr></thead>
            <tbody>{n.lanes.map((l) => <tr key={`${l.source}>${l.target}`}><th scope="row">{l.source} → {l.target}</th><td>{l.lead_time} d</td><td>{l.unit_cost}</td><td>{l.capacity}</td></tr>)}</tbody>
          </table></div>
        </details>
      </section>
      {err && <div className="error" role="alert">{err}</div>}
      <LoadGate load={load} retry={retry} what="simulation history">
        {(runs) => {
          const recs: RunRec[] = runs.flatMap((r) => (r.scenario ? [{ run: r, scenario: r.scenario }] : []));
          return recs.length === 0
            ? <section className="card"><p className="muted">No simulation runs.</p></section>
            : <RunsCard runs={recs} activeRun={null} picked={picked} onToggle={toggle} onView={(id) => shell.go(href.run(id))} onCompare={doCompare} compare={compare} busy={busy} />;
        }}
      </LoadGate>
    </>
  );
}
