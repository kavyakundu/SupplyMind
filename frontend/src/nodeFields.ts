/**
 * Per-node-type field metadata for the designer's inspector: only fields that change a simulation are shown for a type.
 * The relevance table and the numeric bounds are checked against the backend (generated fixtures `node_relevance.json`,
 * `node_schema.json`; the relevance is proven against both engines by backend/tests/test_node_relevance.py).
 */
import type { NodeT } from "./api";
import { KEY_PREFIX, NodeType, TIERS, TYPE_LABEL } from "./network";

export type Scope = "both" | "agent" | "legacy";

export interface FieldDef {
  key: string;
  label: string;
  unit?: string;
  help: string;
  min?: number;
  max?: number;
  /** Strictly greater than this (bom_ratio > 0). */
  exclusiveMin?: number;
  step: number;
  integer?: boolean;
  /** The backend default (a missing value means this). */
  default: number | null;
  /** Rarely needed: shown under "Advanced". */
  advanced?: boolean;
  /** `null` allowed (advertised_reliability: no catalogue claim). */
  nullable?: boolean;
}

export const FIELDS: Record<string, FieldDef> = {
  capacity: { key: "capacity", label: "Capacity", unit: "units/day", step: 10, min: 0, max: 10_000_000, integer: true, default: 1000,
    help: "Most this node can ship (suppliers, factories, warehouses) per day." },
  initial_inventory: { key: "initial_inventory", label: "Starting stock", unit: "units", step: 10, min: 0, max: 10_000_000, integer: true, default: 0,
    help: "Stock on hand on day 0." },
  reorder_point: { key: "reorder_point", label: "Reorder point (s)", unit: "units", step: 5, min: 0, max: 10_000_000, integer: true, default: 0,
    help: "Order more when the inventory position falls to this level." },
  order_up_to: { key: "order_up_to", label: "Order up to (S)", unit: "units", step: 10, min: 0, max: 10_000_000, integer: true, default: 0,
    help: "Target inventory position after ordering. Must be at least the reorder point." },
  reliability: { key: "reliability", label: "Reliability", step: 0.01, min: 0, max: 1, default: 1,
    help: "Chance a shipment leaves on time (1 = never late)." },
  unit_cost: { key: "unit_cost", label: "Unit cost", unit: "per unit", step: 0.5, min: 0, max: 1_000_000, default: 0,
    help: "Price this supplier charges per unit." },
  holding_cost: { key: "holding_cost", label: "Holding cost", unit: "per unit·day", step: 0.05, min: 0, max: 1_000_000, default: 0.1,
    help: "Cost of keeping one unit in stock for a day." },
  demand_mean: { key: "demand_mean", label: "Average daily demand", unit: "units/day", step: 1, min: 0, max: 100_000, default: 0,
    help: "Customer demand at this retailer. A network needs demand to be runnable." },
  stockout_penalty: { key: "stockout_penalty", label: "Stock-out penalty", unit: "per lost unit", step: 0.5, min: 0, max: 1_000_000, default: 5,
    help: "Cost of each unit of demand that could not be served." },
  bom_ratio: { key: "bom_ratio", label: "Parts per finished unit", unit: "parts", step: 0.1, exclusiveMin: 0, max: 100, default: 1, advanced: true,
    help: "Bill of materials: units of input consumed to make one unit." },
  storage_capacity: { key: "storage_capacity", label: "Storage limit", unit: "units", step: 50, min: 0, max: 10_000_000, integer: true, default: 0, advanced: true,
    help: "Most stock this node can hold (0 = unlimited). Respected by the independent-agents engine only." },
  unit_price: { key: "unit_price", label: "Selling price", unit: "per unit", step: 1, min: 0, max: 1_000_000, default: 0, advanced: true,
    help: "What customers pay; used for revenue and profit (both engines)." },
  advertised_reliability: { key: "advertised_reliability", label: "Advertised reliability", step: 0.01, min: 0, max: 1, default: null, nullable: true,
    advanced: true, help: "What buyers are told to expect (blank = no claim). Used by the independent-agents engine when buyers learn from claims." },
  service_level_z: { key: "service_level_z", label: "Safety-stock factor (z)", step: 0.05, min: 0, max: 4, default: 1.65, advanced: true,
    help: "How much safety stock this node keeps against demand swings (1.65 ≈ 95 % service). Independent-agents engine only." },
};

/** field -> scope, per node type, in display order. MUST equal the backend's proven table (nodeFields.test.ts). */
export const RELEVANT: Record<NodeType, Record<string, Scope>> = {
  supplier: { capacity: "both", reliability: "both", unit_cost: "both", advertised_reliability: "agent" },
  manufacturer: { capacity: "both", initial_inventory: "both", reorder_point: "both", order_up_to: "both", holding_cost: "both", bom_ratio: "both",
    storage_capacity: "agent", service_level_z: "agent", advertised_reliability: "agent" },
  warehouse: { capacity: "both", initial_inventory: "both", reorder_point: "both", order_up_to: "both", holding_cost: "both",
    storage_capacity: "agent", service_level_z: "agent", advertised_reliability: "agent" },
  distributor: { capacity: "both", initial_inventory: "both", reorder_point: "both", order_up_to: "both", holding_cost: "both",
    storage_capacity: "agent", service_level_z: "agent", advertised_reliability: "agent" },
  retailer: { initial_inventory: "both", reorder_point: "legacy", order_up_to: "legacy", holding_cost: "both", demand_mean: "both",
    stockout_penalty: "both", unit_price: "both", storage_capacity: "agent", service_level_z: "agent" },
};

export interface TypedField extends FieldDef { scope: Scope }

/** The fields to show for a node type: relevant ones only, basic first, in the table's order. */
export function fieldsFor(type: string): TypedField[] {
  const rel = (RELEVANT as Record<string, Record<string, Scope> | undefined>)[type];
  if (!rel) return [];
  const all = Object.entries(rel).map(([k, scope]) => ({ ...FIELDS[k], scope }));
  return [...all.filter((f) => !f.advanced), ...all.filter((f) => f.advanced)];
}

export const SCOPE_BADGE: Record<Scope, string | null> = { both: null, agent: "agent engine only", legacy: "classic engine only" };

/** Sensible values for a freshly added node (the backend defaults would give e.g. a retailer with no demand). */
export const STARTERS: Record<NodeType, Record<string, number>> = {
  supplier: { capacity: 200, reliability: 0.95, unit_cost: 10 },
  manufacturer: { capacity: 150, initial_inventory: 300, reorder_point: 300, order_up_to: 600, holding_cost: 0.2, storage_capacity: 1500 },
  warehouse: { capacity: 300, initial_inventory: 400, reorder_point: 250, order_up_to: 550, holding_cost: 0.1, storage_capacity: 1200 },
  distributor: { capacity: 200, initial_inventory: 150, reorder_point: 100, order_up_to: 250, holding_cost: 0.15, storage_capacity: 600 },
  retailer: { initial_inventory: 60, reorder_point: 45, order_up_to: 100, demand_mean: 18, holding_cost: 0.3, storage_capacity: 300,
    unit_price: 30, stockout_penalty: 10 },
};

export function newNode(type: NodeType, key: string, n: number): NodeT {
  return { key, name: `${TYPE_LABEL[type]} ${n}`, type, ...STARTERS[type] };
}

/** First unused key for a type: S1, S2, ... (never reuses a key that exists, even when lower numbers were deleted). */
export function nextKey(type: NodeType, taken: Iterable<string>): { key: string; n: number } {
  const used = new Set(taken);
  for (let n = 1; ; n++) if (!used.has(`${KEY_PREFIX[type]}${n}`)) return { key: `${KEY_PREFIX[type]}${n}`, n };
}

/** Client-side range check of one field value (the backend stays authoritative). Returns a message or null. */
export function fieldProblem(def: FieldDef, value: number | null): string | null {
  if (value === null) return def.nullable ? null : `${def.label} is required`;
  if (!Number.isFinite(value)) return `${def.label} must be a number`;
  if (def.integer && !Number.isInteger(value)) return `${def.label} must be a whole number`;
  if (def.min !== undefined && value < def.min) return `${def.label} must be at least ${def.min}`;
  if (def.max !== undefined && value > def.max) return `${def.label} must be at most ${def.max}`;
  if (def.exclusiveMin !== undefined && value <= def.exclusiveMin) return `${def.label} must be greater than ${def.exclusiveMin}`;
  return null;
}

export { TIERS };

/** Lane fields (bounds checked against the backend's `lane_schema.json` fixture). */
export const LANE_FIELDS: Record<"lead_time" | "unit_cost" | "capacity", FieldDef> = {
  lead_time: { key: "lead_time", label: "Lead time", unit: "days", step: 1, min: 1, max: 365, integer: true, default: 2, help: "Days a shipment takes on this lane." },
  unit_cost: { key: "unit_cost", label: "Shipping cost", unit: "per unit", step: 0.1, min: 0, max: 1_000_000, default: 0.5, help: "Transport cost per unit shipped." },
  capacity: { key: "capacity", label: "Lane capacity", unit: "units/day", step: 100, min: 1, max: 10_000_000, integer: true, default: 10000, help: "Most units that can travel on this lane per day." },
};

/** Canvas position (backend bounds: -1,000,000 … 1,000,000; checked against `position_schema.json`). */
export const POSITION_FIELD = (axis: "x" | "y"): FieldDef => ({
  key: axis, label: axis === "x" ? "Canvas position X" : "Canvas position Y", unit: "px", step: 10, min: -1_000_000, max: 1_000_000, default: null, nullable: true,
  help: "Where the node sits on the canvas. Does not affect the simulation.",
});

const val = (n: NodeT, key: string): number => {
  const v = n[key];
  return typeof v === "number" ? v : (FIELDS[key].default ?? 0);
};
const fmt = (x: number) => (Number.isInteger(x) ? x.toLocaleString("en-US") : String(Math.round(x * 100) / 100));

/** The few facts a canvas node shows. Only fields that apply to the node's type (the same table the inspector uses). */
export function summaryFor(n: NodeT): string[] {
  switch (n.type) {
    case "supplier": return [`${Math.round(val(n, "reliability") * 100)}% on time`, `capacity ${fmt(val(n, "capacity"))}/day`];
    case "manufacturer": return [`capacity ${fmt(val(n, "capacity"))}/day`, `stock ${fmt(val(n, "initial_inventory"))}`];
    case "warehouse": return [`stock ${fmt(val(n, "initial_inventory"))}`, val(n, "storage_capacity") > 0 ? `storage ${fmt(val(n, "storage_capacity"))}` : "storage unlimited"];
    case "distributor": return [`stock ${fmt(val(n, "initial_inventory"))}`, `capacity ${fmt(val(n, "capacity"))}/day`];
    case "retailer": return [`demand ${fmt(val(n, "demand_mean"))}/day`, `stock ${fmt(val(n, "initial_inventory"))}`];
    default: return [];
  }
}
