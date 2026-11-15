import { BaseEdge, Edge, EdgeLabelRenderer, EdgeProps, getBezierPath } from "@xyflow/react";
import { memo } from "react";

export type LaneEdgeData = { lead_time: number; unit_cost: number; capacity: number; problem: boolean };
export type LaneFlowEdge = Edge<LaneEdgeData, "lane">;

/** A lane: a directed curve ending in an arrowhead (the marker), labelled with its lead time and shipping cost. */
function LaneEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, markerEnd, selected, data }: EdgeProps<LaneFlowEdge>) {
  const [path, labelX, labelY] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd} className={`lane-edge${selected ? " selected" : ""}${data?.problem ? " problem" : ""}`} interactionWidth={24} />
      {data && (
        <EdgeLabelRenderer>
          <div className={`lane-label${selected ? " selected" : ""}`} style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)` }}>
            {data.lead_time}d · {data.unit_cost}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export default memo(LaneEdge);
