/**
 * Pure state for the network designer: nodes, lanes, selection and the dirty flag. No React, no network access.
 * Rules enforced here are only the cheap, instant ones (direction, duplicates, unique keys); the backend's validation
 * (POST /api/networks/validate) stays authoritative and is shown in the issues panel.
 */
import type { LaneT, Network, NetworkBody, NodeT } from "./api";
import { connectionRule, isNodeType, NodeType, TIERS, tierIndex } from "./network";
import { newNode, nextKey } from "./nodeFields";

export type Selection = { kind: "node"; key: string } | { kind: "lane"; id: string } | null;

export interface DesignerState {
  name: string;
  description: string;
  nodes: NodeT[];
  lanes: LaneT[];
  selected: Selection;
  /** Serialised payload at load/save time; `isDirty` compares against it, so undoing an edit by hand clears the flag. */
  baseline: string;
}

export const laneId = (l: Pick<LaneT, "source" | "target">) => `${l.source}>${l.target}`;
export const DEFAULT_LANE = { lead_time: 2, unit_cost: 0.5, capacity: 10000 } as const;

const COL_W = 250, ROW_H = 120, X0 = 60, Y0 = 60;

/** Canvas position of the n-th (0-based) node of a type: one column per tier. */
export const slot = (type: string, index: number) => ({ x: X0 + Math.max(0, tierIndex(type)) * COL_W, y: Y0 + index * ROW_H });

/** Give every node without a position a slot in its tier column; nodes that already have one are untouched. */
export function autoLayout(nodes: NodeT[], force = false): NodeT[] {
  const count: Record<string, number> = {};
  return nodes.map((n) => {
    const i = count[n.type] ?? 0;
    count[n.type] = i + 1;
    const placed = typeof n.x === "number" && typeof n.y === "number";
    return placed && !force ? n : { ...n, ...slot(n.type, i) };
  });
}

export function toPayload(s: Pick<DesignerState, "name" | "description" | "nodes" | "lanes">, allowIncomplete = false): NetworkBody {
  const body: NetworkBody = {
    name: s.name.trim(), description: s.description,
    nodes: s.nodes.map((n) => ({ ...n, ...(typeof n.x === "number" ? { x: Math.round(n.x) } : {}), ...(typeof n.y === "number" ? { y: Math.round(n.y) } : {}) })),
    lanes: s.lanes.map((l) => ({ ...l })),
  };
  if (allowIncomplete) body.allow_incomplete = true;
  return body;
}

const fingerprint = (s: Pick<DesignerState, "name" | "description" | "nodes" | "lanes">) => JSON.stringify(toPayload(s));

export function blankState(): DesignerState {
  const s = { name: "Untitled network", description: "", nodes: [], lanes: [], selected: null };
  return { ...s, baseline: fingerprint(s) };
}

export function fromNetwork(n: Network): DesignerState {
  const s = { name: n.name, description: n.description ?? "", nodes: autoLayout(structuredClone(n.nodes)), lanes: structuredClone(n.lanes).map((l) => ({ ...DEFAULT_LANE, ...l })), selected: null };   // stored lanes may omit defaulted fields
  return { ...s, baseline: fingerprint(s) };
}

export const isDirty = (s: DesignerState) => fingerprint(s) !== s.baseline;

export type Action =
  | { type: "load"; network: Network }
  | { type: "reset" }
  | { type: "saved"; network: Network }
  | { type: "setName"; name: string }
  | { type: "setDescription"; description: string }
  | { type: "addNode"; nodeType: NodeType; at?: { x: number; y: number } }
  | { type: "moveNode"; key: string; x: number; y: number }
  | { type: "updateNode"; key: string; patch: Partial<NodeT> }
  | { type: "renameKey"; key: string; newKey: string }
  | { type: "deleteNode"; key: string }
  | { type: "connect"; source: string; target: string; lane?: Partial<LaneT> }
  | { type: "updateLane"; id: string; patch: Partial<Pick<LaneT, "lead_time" | "unit_cost" | "capacity">> }
  | { type: "disconnect"; id: string }
  | { type: "autoLayout" }
  | { type: "select"; selection: Selection };

/** Why `source -> target` cannot be added right now, or null. Used by the UI to explain a refused connection. */
export function connectionProblem(s: Pick<DesignerState, "nodes" | "lanes">, source: string, target: string): string | null {
  const a = s.nodes.find((n) => n.key === source), b = s.nodes.find((n) => n.key === target);
  if (!a || !b) return "choose an existing source and target";
  if (source === target) return "a node cannot supply itself";
  const rule = connectionRule(a.type, b.type);
  if (rule) return rule;
  if (s.lanes.some((l) => l.source === source && l.target === target)) return `${source} already supplies ${target}`;
  return null;
}

/** Why `newKey` cannot replace `key`, or null. */
export function renameProblem(s: Pick<DesignerState, "nodes">, key: string, newKey: string): string | null {
  if (!newKey.trim()) return "a node needs a key";
  if (newKey !== newKey.trim()) return "a key cannot start or end with a space";
  if (newKey.length > 40) return "a key can have at most 40 characters";
  if (newKey !== key && s.nodes.some((n) => n.key === newKey)) return `another node already uses the key ${newKey}`;
  return null;
}

/** Lanes that would disappear if the node were deleted (for the warning shown before deleting). */
export const lanesTouching = (s: Pick<DesignerState, "lanes">, key: string) => s.lanes.filter((l) => l.source === key || l.target === key);

export function reducer(s: DesignerState, a: Action): DesignerState {
  switch (a.type) {
    case "load":
    case "saved":
      return fromNetwork(a.network);
    case "reset":
      return blankState();
    case "setName":
      return { ...s, name: a.name };
    case "setDescription":
      return { ...s, description: a.description };
    case "addNode": {
      const { key, n } = nextKey(a.nodeType, s.nodes.map((x) => x.key));
      const sameType = s.nodes.filter((x) => x.type === a.nodeType).length;
      const node = { ...newNode(a.nodeType, key, n), ...(a.at ?? slot(a.nodeType, sameType)) };
      return { ...s, nodes: [...s.nodes, node], selected: { kind: "node", key } };
    }
    case "moveNode":
      return { ...s, nodes: s.nodes.map((n) => (n.key === a.key ? { ...n, x: a.x, y: a.y } : n)) };
    case "updateNode": {
      if (!s.nodes.some((n) => n.key === a.key)) return s;
      const { key: _k, type: _t, ...patch } = a.patch;                 // identity and tier are changed by renameKey / delete + add
      return { ...s, nodes: s.nodes.map((n) => (n.key === a.key ? { ...n, ...patch } : n)) };
    }
    case "renameKey": {
      if (renameProblem(s, a.key, a.newKey) || a.newKey === a.key) return s;
      return {
        ...s,
        nodes: s.nodes.map((n) => (n.key === a.key ? { ...n, key: a.newKey } : n)),
        lanes: s.lanes.map((l) => ({ ...l, source: l.source === a.key ? a.newKey : l.source, target: l.target === a.key ? a.newKey : l.target })),
        selected: s.selected?.kind === "node" && s.selected.key === a.key ? { kind: "node", key: a.newKey }
          : s.selected?.kind === "lane" ? { kind: "lane", id: s.selected.id.split(">").map((k) => (k === a.key ? a.newKey : k)).join(">") } : s.selected,
      };
    }
    case "deleteNode": {
      if (!s.nodes.some((n) => n.key === a.key)) return s;
      const gone = new Set(lanesTouching(s, a.key).map(laneId));
      return {
        ...s,
        nodes: s.nodes.filter((n) => n.key !== a.key),
        lanes: s.lanes.filter((l) => !gone.has(laneId(l))),
        selected: s.selected && ((s.selected.kind === "node" && s.selected.key === a.key) || (s.selected.kind === "lane" && gone.has(s.selected.id))) ? null : s.selected,
      };
    }
    case "connect": {
      if (connectionProblem(s, a.source, a.target)) return s;
      const lane: LaneT = { source: a.source, target: a.target, ...DEFAULT_LANE, ...a.lane };
      return { ...s, lanes: [...s.lanes, lane], selected: { kind: "lane", id: laneId(lane) } };
    }
    case "updateLane":
      return { ...s, lanes: s.lanes.map((l) => (laneId(l) === a.id ? { ...l, ...a.patch } : l)) };
    case "disconnect":
      return { ...s, lanes: s.lanes.filter((l) => laneId(l) !== a.id), selected: s.selected?.kind === "lane" && s.selected.id === a.id ? null : s.selected };
    case "autoLayout":
      return { ...s, nodes: autoLayout(s.nodes, true) };
    case "select":
      return { ...s, selected: a.selection };
  }
}

/** A node type that is not one of the five tiers cannot be drawn or edited by the designer. */
export const hasUnknownTypes = (s: Pick<DesignerState, "nodes">) => s.nodes.some((n) => !isNodeType(n.type));
export { TIERS };
