import { Handle, Node, NodeProps, Position } from "@xyflow/react";
import { memo } from "react";
import type { NodeT } from "../../api";
import { COLORS } from "../../Graph";
import { isNodeType, TYPE_LABEL } from "../../network";
import { summaryFor } from "../../nodeFields";

export const NODE_W = 190;
export const NODE_H = 88;

export type SupplyNodeData = { node: NodeT; errors: number; warnings: number };
export type SupplyFlowNode = Node<SupplyNodeData, "supply">;

/**
 * One node of the supply chain on the canvas: key and name, the tier, and only the facts that apply to that tier.
 * Suppliers only supply (no incoming handle); retailers only receive (no outgoing handle). The accessible name is
 * set by the canvas (`ariaLabel`); the visible text here is a subset of it.
 */
function SupplyNode({ data, selected }: NodeProps<SupplyFlowNode>) {
  const n = data.node;
  const tier = isNodeType(n.type) ? n.type : null;
  return (
    <div className={`sn${selected ? " selected" : ""}${data.errors ? " has-error" : ""}`} style={{ borderLeftColor: tier ? COLORS[tier] : "#64748b", width: NODE_W, minHeight: NODE_H }}>
      {n.type !== "supplier" && <Handle type="target" position={Position.Left} className="sn-handle" isConnectableStart={false} />}
      <div className="sn-head">
        <b className="sn-key">{n.key}</b>
        <span className="sn-type" style={{ color: tier ? undefined : "inherit" }}>{tier ? TYPE_LABEL[tier] : n.type}</span>
        {data.errors > 0 && <span className="sn-flag err" title={`${data.errors} error${data.errors === 1 ? "" : "s"}`}>⚠ {data.errors}</span>}
        {data.errors === 0 && data.warnings > 0 && <span className="sn-flag warn" title={`${data.warnings} warning${data.warnings === 1 ? "" : "s"}`}>! {data.warnings}</span>}
      </div>
      <div className="sn-name">{n.name}</div>
      <ul className="sn-facts">{summaryFor(n).map((f) => <li key={f}>{f}</li>)}</ul>
      {n.type !== "retailer" && <Handle type="source" position={Position.Right} className="sn-handle" isConnectableEnd={false} />}
    </div>
  );
}

export default memo(SupplyNode);
