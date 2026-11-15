import {
  Background, FinalConnectionState, Controls, EdgeChange, MarkerType, MiniMap, NodeChange, ReactFlow, ReactFlowProvider, useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Dispatch, DragEvent, useCallback, useMemo, useState } from "react";
import type { Issue } from "../../api";
import { Action, connectionProblem, DesignerState, laneId } from "../../designerReducer";
import { COLORS } from "../../Graph";
import { isNodeType, NodeType, TIERS, TYPE_LABEL } from "../../network";
import { summaryFor } from "../../nodeFields";
import LaneEdge, { LaneFlowEdge } from "./LaneEdge";
import SupplyNode, { NODE_H, NODE_W, SupplyFlowNode } from "./SupplyNode";

const nodeTypes = { supply: SupplyNode };
const edgeTypes = { lane: LaneEdge };
export const DND_TYPE = "application/x-supplymind-node";

interface Props {
  state: DesignerState;
  dispatch: Dispatch<Action>;
  issues: Issue[];
  /** Delete key on the canvas: the designer decides (it confirms when connections would go too). */
  onRequestDelete: (req: { nodes: string[]; lanes: string[] }) => void;
  onAdd: (t: NodeType, at?: { x: number; y: number }) => void;
}

/**
 * The visual editor. It owns NO network data: nodes, lanes, positions and selection all come from the designer's reducer
 * state (the same state the forms edit), and every change goes back through `dispatch`. The only local state is the
 * measured size of each node (a rendering cache) and the notice explaining a refused connection.
 */
function CanvasInner({ state, dispatch, issues, onRequestDelete, onAdd }: Props) {
  const rf = useReactFlow();
  const [sizes, setSizes] = useState<Record<string, { width: number; height: number }>>({});
  const [notice, setNotice] = useState("");
  const [startedWithNodes] = useState(state.nodes.length > 0);      // an empty canvas keeps its viewport: dropped nodes must not make it jump

  const flowNodes = useMemo<SupplyFlowNode[]>(() => state.nodes.filter((n) => isNodeType(n.type)).map((n, i) => {
    const mine = issues.filter((x) => x.node === n.key);
    const sel = state.selected?.kind === "node" && state.selected.key === n.key;
    return {
      id: n.key, type: "supply", position: { x: typeof n.x === "number" ? n.x : 60 + i * 20, y: typeof n.y === "number" ? n.y : 60 + i * 20 },
      selected: sel, initialWidth: NODE_W, initialHeight: NODE_H, measured: sizes[n.key],
      ariaLabel: `${n.key}, ${n.name}, ${TYPE_LABEL[n.type as NodeType]}. ${summaryFor(n).join(", ")}${mine.length ? `. ${mine.length} problem${mine.length === 1 ? "" : "s"}` : ""}`,
      data: { node: n, errors: mine.filter((x) => x.severity === "error").length, warnings: mine.filter((x) => x.severity === "warning").length },
    };
  }), [state.nodes, state.selected, issues, sizes]);

  const flowEdges = useMemo<LaneFlowEdge[]>(() => state.lanes.map((l) => {
    const id = laneId(l);
    return {
      id, source: l.source, target: l.target, type: "lane", selected: state.selected?.kind === "lane" && state.selected.id === id,
      markerEnd: { type: MarkerType.ArrowClosed, width: 20, height: 20 },
      ariaLabel: `${l.source} supplies ${l.target}, lead time ${l.lead_time} days, shipping cost ${l.unit_cost}, capacity ${l.capacity} per day`,
      data: { lead_time: l.lead_time, unit_cost: l.unit_cost, capacity: l.capacity, problem: issues.some((i) => i.lane && i.lane[0] === l.source && i.lane[1] === l.target) },
    };
  }), [state.lanes, state.selected, issues]);

  const onNodesChange = useCallback((changes: NodeChange<SupplyFlowNode>[]) => {
    for (const c of changes) {
      if (c.type === "position" && c.position) dispatch({ type: "moveNode", key: c.id, x: Math.round(c.position.x), y: Math.round(c.position.y) });
      else if (c.type === "select" && c.selected) dispatch({ type: "select", selection: { kind: "node", key: c.id } });
      else if (c.type === "dimensions" && c.dimensions) {
        const { width, height } = c.dimensions;
        setSizes((s) => (s[c.id]?.width === width && s[c.id]?.height === height ? s : { ...s, [c.id]: { width, height } }));
      }
    }
  }, [dispatch]);

  const onEdgesChange = useCallback((changes: EdgeChange<LaneFlowEdge>[]) => {
    for (const c of changes) if (c.type === "select" && c.selected) dispatch({ type: "select", selection: { kind: "lane", id: c.id } });
  }, [dispatch]);

  const isValidConnection = useCallback((c: { source: string; target: string }) => connectionProblem(state, c.source, c.target) === null, [state]);

  const onConnect = useCallback((c: { source: string; target: string }) => {
    setNotice("");
    dispatch({ type: "connect", source: c.source, target: c.target });
  }, [dispatch]);

  const onConnectEnd = useCallback((_: unknown, st: FinalConnectionState) => {
    if (st.toNode && st.fromNode && st.isValid === false) {
      setNotice(`Cannot connect ${st.fromNode.id} → ${st.toNode.id}: ${connectionProblem(state, st.fromNode.id, st.toNode.id) ?? "not allowed"}.`);
    }
  }, [state]);

  const onDragOver = (e: DragEvent) => { if (e.dataTransfer.types.includes(DND_TYPE)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } };
  const onDrop = (e: DragEvent) => {
    const t = e.dataTransfer.getData(DND_TYPE);
    if (!isNodeType(t)) return;
    e.preventDefault();
    const p = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
    onAdd(t, { x: Math.round(p.x - NODE_W / 2), y: Math.round(p.y - NODE_H / 2) });
  };

  return (
    <div className="canvas-wrap">
      <div className="canvas-bar" role="toolbar" aria-label="Canvas tools">
        <span className="muted small">Drag a node type onto the canvas:</span>
        {TIERS.map((t) => (
          <button key={t} className="palette-item" draggable aria-label={`Add ${TYPE_LABEL[t]}`} onClick={() => onAdd(t)}
            onDragStart={(e) => { e.dataTransfer.setData(DND_TYPE, t); e.dataTransfer.effectAllowed = "copy"; }}>
            <span className="swatch" style={{ background: COLORS[t] }} aria-hidden="true" /> {TYPE_LABEL[t]}
          </button>
        ))}
        <span className="spacer" />
        <button onClick={() => rf.fitView({ padding: 0.2, duration: 200 })}>Fit to view</button>
        <button onClick={() => dispatch({ type: "autoLayout" })} disabled={state.nodes.length === 0} title="Move every node to its tier column">Auto-arrange</button>
      </div>
      <p className="canvas-notice" role="status" aria-live="polite">{notice}</p>
      <div className="canvas" role="region" aria-label="Network canvas" onDragOver={onDragOver} onDrop={onDrop}>
        <ReactFlow<SupplyFlowNode, LaneFlowEdge>
          nodes={flowNodes} edges={flowEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect} onConnectEnd={onConnectEnd}
          isValidConnection={isValidConnection}
          onBeforeDelete={async ({ nodes, edges }) => { onRequestDelete({ nodes: nodes.map((n) => n.id), lanes: edges.map((e) => e.id) }); return false; }}
          onPaneClick={() => dispatch({ type: "select", selection: null })}
          deleteKeyCode={["Backspace", "Delete"]} multiSelectionKeyCode={null} selectionKeyCode={null}
          fitView={startedWithNodes} fitViewOptions={{ padding: 0.2, maxZoom: 1 }} minZoom={0.25} maxZoom={1.75} colorMode="system"
          nodesConnectable elementsSelectable>
          <Background gap={20} />
          <Controls showInteractive={false} fitViewOptions={{ padding: 0.2 }} />
          {state.nodes.length > 4 && <MiniMap pannable zoomable ariaLabel="Overview of the network" nodeColor={(n) => COLORS[(n.data as { node: { type: string } }).node.type] ?? "#64748b"} />}
        </ReactFlow>
        {state.nodes.length === 0 && (
          <div className="canvas-empty">
            <h3>An empty canvas</h3>
            <p>Drag a <b>Supplier</b> from the toolbar onto the canvas (or click it), then add the tiers that follow.</p>
            <p>Connect nodes by dragging from the dot on the <b>right</b> of one node to the dot on the <b>left</b> of another.
              Everything here can also be done in the Forms view.</p>
          </div>
        )}
      </div>
      <p className="muted small canvas-help">
        Click to select · drag to move · drag from a node’s right dot to connect · Delete removes the selection · scroll to zoom, drag the background to pan.
        Keyboard: Tab to a node, Enter selects it, arrow keys move it.
      </p>
    </div>
  );
}

export default function Canvas(props: Props) {
  return <ReactFlowProvider><CanvasInner {...props} /></ReactFlowProvider>;
}
