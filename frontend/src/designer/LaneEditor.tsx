import type { Dispatch } from "react";
import type { Issue } from "../api";
import { Action, DesignerState, laneId } from "../designerReducer";
import { LANE_FIELDS } from "../nodeFields";
import { NumberField } from "./fields";

/** Edit one selected connection (used beside the canvas; the Forms view has the same controls in its table). */
export default function LaneEditor({ state, id, dispatch, issues }: { state: DesignerState; id: string; dispatch: Dispatch<Action>; issues: Issue[] }) {
  const lane = state.lanes.find((l) => laneId(l) === id);
  if (!lane) return null;
  const name = (k: string) => state.nodes.find((n) => n.key === k)?.name ?? k;
  const mine = issues.filter((i) => i.lane && i.lane[0] === lane.source && i.lane[1] === lane.target);
  return (
    <div className="node-editor" role="group" aria-labelledby="lane-h">
      <h3 id="lane-h">{lane.source} → {lane.target}</h3>
      <p className="muted small">{name(lane.source)} supplies {name(lane.target)}. Goods flow in this direction only.</p>
      {mine.length > 0 && <ul className="inline-issues">{mine.map((i, k) => <li key={k} className={i.severity}>{i.message}</li>)}</ul>}
      <div className="form">
        {(["lead_time", "unit_cost", "capacity"] as const).map((f) => (
          <NumberField key={`${id}:${f}`} def={LANE_FIELDS[f]} value={lane[f]} onCommit={(v) => v !== null && dispatch({ type: "updateLane", id, patch: { [f]: v } })} />
        ))}
      </div>
      <div className="row"><button className="danger" onClick={() => dispatch({ type: "disconnect", id })}>Remove connection {lane.source} → {lane.target}</button></div>
    </div>
  );
}
