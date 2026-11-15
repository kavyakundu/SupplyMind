import { describe, expect, it } from "vitest";
import { connectionRule, TIERS } from "./network";
import { FIELDS, fieldProblem, fieldsFor, newNode, nextKey, RELEVANT, STARTERS } from "./nodeFields";
import { fx } from "./test/fixtures";

describe("node field metadata agrees with the backend", () => {
  it("shows exactly the fields the backend proved relevant, for every node type and scope", () => {
    expect(RELEVANT).toEqual(fx.nodeRelevance);
  });

  it("has a definition for every field the backend can store (and nothing the backend does not know)", () => {
    expect(Object.keys(FIELDS).sort()).toEqual(Object.keys(fx.nodeSchema).sort());
  });

  it.each(Object.keys(FIELDS))("%s: label bounds and default equal the backend's", (key) => {
    const f = FIELDS[key], s = fx.nodeSchema[key];
    expect({ min: f.min, max: f.max, exclusiveMin: f.exclusiveMin, default: f.default })
      .toEqual({ min: s.minimum, max: s.maximum, exclusiveMin: s.exclusiveMinimum, default: s.default });
  });

  it("marks integer fields as integers where the backend takes ints", () => {
    for (const k of ["capacity", "initial_inventory", "reorder_point", "order_up_to", "storage_capacity"]) expect(FIELDS[k].integer).toBe(true);
    for (const k of ["reliability", "unit_cost", "demand_mean", "bom_ratio"]) expect(FIELDS[k].integer).toBeFalsy();
  });
});

describe("fieldsFor", () => {
  it("never offers a field that does nothing for that type", () => {
    expect(fieldsFor("supplier").map((f) => f.key)).not.toContain("demand_mean");
    expect(fieldsFor("supplier").map((f) => f.key)).not.toContain("initial_inventory");
    expect(fieldsFor("retailer").map((f) => f.key)).not.toContain("capacity");
    expect(fieldsFor("retailer").map((f) => f.key)).not.toContain("reliability");
    expect(fieldsFor("warehouse").map((f) => f.key)).not.toContain("bom_ratio");
    expect(fieldsFor("manufacturer").map((f) => f.key)).toContain("bom_ratio");
  });

  it("lists basic fields before advanced ones and tags engine-specific fields", () => {
    const f = fieldsFor("retailer");
    const firstAdvanced = f.findIndex((x) => x.advanced);
    expect(f.slice(firstAdvanced).every((x) => x.advanced)).toBe(true);
    expect(f.find((x) => x.key === "reorder_point")!.scope).toBe("legacy");
    expect(f.find((x) => x.key === "unit_price")!.scope).toBe("both");           // since 2026-11-16 the classic engine prices sales too
    expect(f.find((x) => x.key === "demand_mean")!.scope).toBe("both");
  });

  it("returns nothing for an unknown type instead of throwing", () => {
    expect(fieldsFor("teleporter")).toEqual([]);
  });
});

describe("starter values for new nodes", () => {
  it.each(TIERS)("%s: only relevant fields, all inside the backend's bounds, with a coherent stock policy", (type) => {
    const s = STARTERS[type];
    for (const [k, v] of Object.entries(s)) {
      expect(Object.keys(RELEVANT[type])).toContain(k);
      expect(fieldProblem(FIELDS[k], v)).toBeNull();
    }
    if ("order_up_to" in s) expect(s.order_up_to).toBeGreaterThanOrEqual(s.reorder_point);
    if (s.storage_capacity) expect(s.storage_capacity).toBeGreaterThanOrEqual(Math.max(s.initial_inventory ?? 0, s.order_up_to ?? 0));
  });

  it("gives a retailer demand and a supplier a capacity so a fresh network can become runnable", () => {
    expect(newNode("retailer", "R1", 1).demand_mean).toBeGreaterThan(0);
    expect(newNode("supplier", "S1", 1).capacity).toBeGreaterThan(0);
  });
});

describe("keys, field validation and connection rules", () => {
  it("generates the first unused key and never reuses an existing one", () => {
    expect(nextKey("supplier", [])).toEqual({ key: "S1", n: 1 });
    expect(nextKey("supplier", ["S1", "S3"])).toEqual({ key: "S2", n: 2 });
    expect(nextKey("retailer", ["S1", "R1", "R2"]).key).toBe("R3");
  });

  it("explains out-of-range values in words", () => {
    expect(fieldProblem(FIELDS.reliability, 1.5)).toMatch(/at most 1/);
    expect(fieldProblem(FIELDS.capacity, -1)).toMatch(/at least 0/);
    expect(fieldProblem(FIELDS.capacity, 2.5)).toMatch(/whole number/);
    expect(fieldProblem(FIELDS.bom_ratio, 0)).toMatch(/greater than 0/);
    expect(fieldProblem(FIELDS.capacity, NaN)).toMatch(/number/);
    expect(fieldProblem(FIELDS.capacity, null)).toMatch(/required/);
    expect(fieldProblem(FIELDS.advertised_reliability, null)).toBeNull();
    expect(fieldProblem(FIELDS.reliability, 0.95)).toBeNull();
  });

  it("allows lanes only downstream (skipping tiers is fine) and says why otherwise", () => {
    expect(connectionRule("supplier", "manufacturer")).toBeNull();
    expect(connectionRule("supplier", "retailer")).toBeNull();
    expect(connectionRule("manufacturer", "supplier")).toMatch(/downstream/);
    expect(connectionRule("warehouse", "warehouse")).toMatch(/downstream/);
    expect(connectionRule("retailer", "distributor")).not.toBeNull();
    expect(connectionRule("supplier", "mystery")).toMatch(/unknown/);
  });
});

import { LANE_FIELDS } from "./nodeFields";
import { DEFAULT_LANE } from "./designerReducer";

describe("lane fields agree with the backend", () => {
  it.each(Object.keys(LANE_FIELDS))("%s: bounds and default equal the backend's", (key) => {
    const f = LANE_FIELDS[key as keyof typeof LANE_FIELDS], s = fx.laneSchema[key];
    expect({ min: f.min, max: f.max, default: f.default }).toEqual({ min: s.minimum, max: s.maximum, default: s.default });
  });
  it("new lanes start with the backend defaults", () => {
    expect(DEFAULT_LANE).toEqual({ lead_time: 2, unit_cost: 0.5, capacity: 10000 });
  });
});

import { summaryFor, POSITION_FIELD } from "./nodeFields";

describe("canvas node summaries show only what applies to the node type", () => {
  const base = (type: string, extra: object = {}) => ({ key: "X", name: "n", type, ...extra });
  it("supplier: reliability and capacity, nothing about stock or demand", () => {
    expect(summaryFor(base("supplier", { reliability: 0.9, capacity: 1200 }))).toEqual(["90% on time", "capacity 1,200/day"]);
  });
  it("manufacturer: production capacity and stock", () => expect(summaryFor(base("manufacturer", { capacity: 150, initial_inventory: 300 }))).toEqual(["capacity 150/day", "stock 300"]));
  it("warehouse: inventory and storage (or unlimited)", () => {
    expect(summaryFor(base("warehouse", { initial_inventory: 400, storage_capacity: 1200 }))).toEqual(["stock 400", "storage 1,200"]);
    expect(summaryFor(base("warehouse", { initial_inventory: 5 }))).toEqual(["stock 5", "storage unlimited"]);
  });
  it("distributor: inventory and capacity", () => expect(summaryFor(base("distributor", { initial_inventory: 150, capacity: 200 }))).toEqual(["stock 150", "capacity 200/day"]));
  it("retailer: demand and stock, never a capacity", () => {
    const s = summaryFor(base("retailer", { demand_mean: 18, initial_inventory: 60, capacity: 999 }));
    expect(s).toEqual(["demand 18/day", "stock 60"]);
  });
  it("uses the backend defaults for missing values and shows decimals compactly", () => {
    expect(summaryFor(base("supplier"))).toEqual(["100% on time", "capacity 1,000/day"]);
    expect(summaryFor(base("retailer", { demand_mean: 12.345 }))[0]).toBe("demand 12.35/day");
    expect(summaryFor(base("teleporter"))).toEqual([]);
  });
  it("position fields have the backend's bounds", () => {
    for (const a of ["x", "y"] as const) {
      const f = POSITION_FIELD(a), s = fx.positionSchema[a];
      expect({ min: f.min, max: f.max }).toEqual({ min: s.minimum, max: s.maximum });
    }
  });
});
