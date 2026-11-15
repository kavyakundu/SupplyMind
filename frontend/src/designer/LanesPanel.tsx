import { Dispatch, useId, useState } from "react";
import type { Issue } from "../api";
import { Action, connectionProblem, DEFAULT_LANE, DesignerState, laneId } from "../designerReducer";
import { isNodeType, TYPE_LABEL } from "../network";
import { LANE_FIELDS } from "../nodeFields";
import { NumberField } from "./fields";

const nodeLabel = (n: { key: string; name: string; type: string }) => `${n.key} · ${n.name} (${isNodeType(n.type) ? TYPE_LABEL[n.type] : n.type})`;

export default function LanesPanel({ state, dispatch, issues }: { state: DesignerState; dispatch: Dispatch<Action>; issues: Issue[] }) {
  const uid = useId();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [lane, setLane] = useState<{ lead_time: number | null; unit_cost: number | null; capacity: number | null }>({ ...DEFAULT_LANE });
  const name = (k: string) => state.nodes.find((n) => n.key === k)?.name ?? k;

  const problem = from && to ? connectionProblem(state, from, to) : null;
  const ready = !!from && !!to && !problem && lane.lead_time !== null && lane.unit_cost !== null && lane.capacity !== null;
  const add = () => {
    dispatch({ type: "connect", source: from, target: to, lane: { lead_time: lane.lead_time!, unit_cost: lane.unit_cost!, capacity: lane.capacity! } });
    setTo("");
  };
  const sel = state.selected?.kind === "lane" ? state.selected.id : null;

  return (
    <section className="card" aria-labelledby="lanes-h">
      <h2 id="lanes-h">Connections <span className="count">{state.lanes.length}</span></h2>
      <p className="muted small">Each connection is a directed lane: goods flow from the <b>supplying</b> node to the <b>receiving</b> node,
        downstream only (supplier → manufacturer → warehouse → distributor → retailer).</p>

      {state.lanes.length === 0 ? (
        <div className="empty"><p className="muted">{state.nodes.length < 2 ? "Add at least two nodes, then connect them here." : "No connections yet. Choose what supplies what below."}</p></div>
      ) : (
        <div className="tablewrap"><table className="lanes">
          <caption className="sr-only">Connections between nodes</caption>
          <thead><tr><th>Direction</th><th>{LANE_FIELDS.lead_time.label}</th><th>{LANE_FIELDS.unit_cost.label}</th><th>{LANE_FIELDS.capacity.label}</th><th><span className="sr-only">Remove</span></th></tr></thead>
          <tbody>
            {state.lanes.map((l) => {
              const id = laneId(l);
              const mine = issues.filter((i) => i.lane && i.lane[0] === l.source && i.lane[1] === l.target);
              return (
                <tr key={id} className={sel === id ? "sel" : ""} aria-current={sel === id ? "true" : undefined}>
                  <th scope="row">
                    <button className="ghost link" onClick={() => dispatch({ type: "select", selection: { kind: "lane", id } })}>
                      <b>{l.source}</b> → <b>{l.target}</b>
                    </button>
                    <div className="muted small">{name(l.source)} → {name(l.target)}</div>
                    {mine.map((i, k) => <div key={k} className={`field-${i.severity}`}>{i.message}</div>)}
                  </th>
                  {(["lead_time", "unit_cost", "capacity"] as const).map((f) => (
                    <td key={f}><NumberField compact def={LANE_FIELDS[f]} srContext={`for ${l.source} to ${l.target}`} value={l[f]} onCommit={(v) => v !== null && dispatch({ type: "updateLane", id, patch: { [f]: v } })} /></td>
                  ))}
                  <td><button className="ghost danger-text" onClick={() => dispatch({ type: "disconnect", id })} aria-label={`Remove connection ${l.source} to ${l.target}`}>Remove</button></td>
                </tr>
              );
            })}
          </tbody>
        </table></div>
      )}

      <fieldset className="add-lane" disabled={state.nodes.length < 2}>
        <legend>Add a connection</legend>
        <div className="form">
          <div className="field">
            <label htmlFor={`${uid}-from`}>From (supplies)</label>
            <select id={`${uid}-from`} value={from} onChange={(e) => setFrom(e.target.value)}>
              <option value="">Choose a node…</option>
              {state.nodes.map((n) => <option key={n.key} value={n.key}>{nodeLabel(n)}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor={`${uid}-to`}>To (receives)</label>
            <select id={`${uid}-to`} value={to} onChange={(e) => setTo(e.target.value)}>
              <option value="">Choose a node…</option>
              {state.nodes.map((n) => <option key={n.key} value={n.key}>{nodeLabel(n)}</option>)}
            </select>
          </div>
          {(["lead_time", "unit_cost", "capacity"] as const).map((f) => (
            <NumberField key={f} def={LANE_FIELDS[f]} value={lane[f]} onCommit={(v) => setLane((x) => ({ ...x, [f]: v }))} />
          ))}
        </div>
        <p className={problem ? "field-error" : "muted small"} role="status">
          {problem ?? (from && to ? `${from} will supply ${to}.` : "Pick the supplying and the receiving node.")}
        </p>
        <button className="primary" disabled={!ready} onClick={add}>Add connection</button>
      </fieldset>
    </section>
  );
}
