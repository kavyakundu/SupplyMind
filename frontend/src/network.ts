/** Network structure rules shared by the graph view and the designer. (Authoritative validation lives in the backend.) */

export const TIERS = ["supplier", "manufacturer", "warehouse", "distributor", "retailer"] as const;
export type NodeType = (typeof TIERS)[number];

export const TYPE_LABEL: Record<NodeType, string> = {
  supplier: "Supplier", manufacturer: "Manufacturer", warehouse: "Warehouse", distributor: "Distributor", retailer: "Retailer",
};
/** Letter used to generate node keys: S1, M1, W1, D1, R1 ... */
export const KEY_PREFIX: Record<NodeType, string> = { supplier: "S", manufacturer: "M", warehouse: "W", distributor: "D", retailer: "R" };

export const isNodeType = (t: unknown): t is NodeType => typeof t === "string" && (TIERS as readonly string[]).includes(t);
export const tierIndex = (t: string): number => (TIERS as readonly string[]).indexOf(t);

/** Goods flow strictly downstream: supplier -> manufacturer -> warehouse -> distributor -> retailer (skipping tiers is allowed). */
export function connectionRule(sourceType: string, targetType: string): string | null {
  const s = tierIndex(sourceType), t = tierIndex(targetType);
  if (s < 0 || t < 0) return "unknown node type";
  if (s >= t) return `lanes flow downstream (${TIERS.join(" → ")}): a ${sourceType} cannot supply a ${targetType}`;
  return null;
}
