import { describe, expect, it } from "vitest";
import type { Network } from "./api";
import {
  Action, autoLayout, DEFAULT_LANE, blankState, connectionProblem, DesignerState, fromNetwork, isDirty, laneId, lanesTouching, reducer, renameProblem,
  slot, toPayload,
} from "./designerReducer";
import { fx } from "./test/fixtures";

const run = (s: DesignerState, ...actions: Action[]) => actions.reduce(reducer, s);
const sample = (): DesignerState => fromNetwork(structuredClone(fx.network) as Network);
const keys = (s: DesignerState) => s.nodes.map((n) => n.key);

describe("adding nodes", () => {
  it("generates keys per type, places nodes in their tier column and selects the new node", () => {
    const s = run(blankState(), { type: "addNode", nodeType: "supplier" }, { type: "addNode", nodeType: "supplier" }, { type: "addNode", nodeType: "retailer" });
    expect(keys(s)).toEqual(["S1", "S2", "R1"]);
    expect(s.nodes[0]).toMatchObject({ type: "supplier", ...slot("supplier", 0) });
    expect(s.nodes[1]).toMatchObject(slot("supplier", 1));
    expect(s.nodes[2].x).toBeGreaterThan(s.nodes[0].x!);                  // retailers sit to the right of suppliers
    expect(s.selected).toEqual({ kind: "node", key: "R1" });
  });

  it("reuses a freed key only after it is really free, never colliding with an existing node", () => {
    let s = run(blankState(), { type: "addNode", nodeType: "supplier" }, { type: "addNode", nodeType: "supplier" }, { type: "deleteNode", key: "S1" });
    s = reducer(s, { type: "addNode", nodeType: "supplier" });
    expect(keys(s)).toEqual(["S2", "S1"]);
    expect(new Set(keys(s)).size).toBe(2);
  });

  it("starts a new retailer with demand so a minimal network can become runnable", () => {
    const s = reducer(blankState(), { type: "addNode", nodeType: "retailer" });
    expect(s.nodes[0].demand_mean).toBeGreaterThan(0);
  });
});

describe("connecting", () => {
  const two = () => run(blankState(), { type: "addNode", nodeType: "supplier" }, { type: "addNode", nodeType: "manufacturer" });

  it("adds a lane with default lead time, cost and capacity, and selects it", () => {
    const s = reducer(two(), { type: "connect", source: "S1", target: "M1" });
    expect(s.lanes).toEqual([{ source: "S1", target: "M1", lead_time: 2, unit_cost: 0.5, capacity: 10000 }]);
    expect(s.selected).toEqual({ kind: "lane", id: "S1>M1" });
  });

  it("refuses upstream, self, unknown and duplicate connections without changing state, and says why", () => {
    const base = reducer(two(), { type: "connect", source: "S1", target: "M1" });
    expect(connectionProblem(base, "M1", "S1")).toMatch(/downstream/);
    expect(connectionProblem(base, "S1", "S1")).toMatch(/itself/);
    expect(connectionProblem(base, "S1", "ZZ")).toMatch(/existing/);
    expect(connectionProblem(base, "S1", "M1")).toMatch(/already/);
    for (const [source, target] of [["M1", "S1"], ["S1", "S1"], ["S1", "ZZ"], ["S1", "M1"]]) {
      expect(reducer(base, { type: "connect", source, target })).toBe(base);
    }
  });

  it("accepts custom lane values and lets them be edited, leaving other lanes alone", () => {
    let s = run(sample(), { type: "connect", source: "S1", target: "W1", lane: { lead_time: 5 } });
    expect(s.lanes.at(-1)).toMatchObject({ source: "S1", target: "W1", lead_time: 5 });
    const before = s.lanes.filter((l) => laneId(l) !== "S1>W1");
    s = reducer(s, { type: "updateLane", id: "S1>W1", patch: { capacity: 77, lead_time: 9 } });
    expect(s.lanes.find((l) => laneId(l) === "S1>W1")).toMatchObject({ capacity: 77, lead_time: 9 });
    expect(s.lanes.filter((l) => laneId(l) !== "S1>W1")).toEqual(before);
  });

  it("disconnects one lane and clears its selection", () => {
    const s0 = reducer(sample(), { type: "select", selection: { kind: "lane", id: "S1>M1" } });
    const s = reducer(s0, { type: "disconnect", id: "S1>M1" });
    expect(s.lanes.some((l) => laneId(l) === "S1>M1")).toBe(false);
    expect(s.lanes).toHaveLength(s0.lanes.length - 1);
    expect(s.selected).toBeNull();
  });
});

describe("deleting and renaming nodes", () => {
  it("deleting a node removes exactly its lanes and reports them beforehand", () => {
    const s0 = sample();
    const touching = lanesTouching(s0, "M1");
    expect(touching.length).toBeGreaterThan(1);
    const s = reducer(s0, { type: "deleteNode", key: "M1" });
    expect(keys(s)).not.toContain("M1");
    expect(s.lanes).toHaveLength(s0.lanes.length - touching.length);
    expect(s.lanes.every((l) => l.source !== "M1" && l.target !== "M1")).toBe(true);
    expect(s.nodes).toHaveLength(s0.nodes.length - 1);
  });

  it("clears the selection only when the selected item disappears", () => {
    const sel = reducer(sample(), { type: "select", selection: { kind: "node", key: "R1" } });
    expect(reducer(sel, { type: "deleteNode", key: "S1" }).selected).toEqual({ kind: "node", key: "R1" });
    expect(reducer(sel, { type: "deleteNode", key: "R1" }).selected).toBeNull();
    const lane = reducer(sample(), { type: "select", selection: { kind: "lane", id: "S1>M1" } });
    expect(reducer(lane, { type: "deleteNode", key: "S1" }).selected).toBeNull();
  });

  it("deleting an unknown node is a no-op", () => {
    const s = sample();
    expect(reducer(s, { type: "deleteNode", key: "nope" })).toBe(s);
  });

  it("renaming a key updates every lane that refers to it and the selection", () => {
    const s0 = reducer(sample(), { type: "select", selection: { kind: "node", key: "M1" } });
    const refs = lanesTouching(s0, "M1").length;
    const s = reducer(s0, { type: "renameKey", key: "M1", newKey: "FACTORY" });
    expect(keys(s)).toContain("FACTORY");
    expect(lanesTouching(s, "FACTORY")).toHaveLength(refs);
    expect(s.lanes.some((l) => l.source === "M1" || l.target === "M1")).toBe(false);
    expect(s.selected).toEqual({ kind: "node", key: "FACTORY" });
    expect(connectionProblem(s, "S1", "FACTORY")).toMatch(/already/);       // the renamed lane still counts as existing
  });

  it("refuses an empty, padded, over-long or already used key", () => {
    const s = sample();
    expect(renameProblem(s, "M1", "")).toMatch(/needs a key/);
    expect(renameProblem(s, "M1", " X")).toMatch(/space/);
    expect(renameProblem(s, "M1", "x".repeat(41))).toMatch(/40/);
    expect(renameProblem(s, "M1", "W1")).toMatch(/already uses/);
    expect(renameProblem(s, "M1", "M1")).toBeNull();
    expect(reducer(s, { type: "renameKey", key: "M1", newKey: "W1" })).toBe(s);
  });

  it("changing fields never changes a node's key or tier", () => {
    const s = reducer(sample(), { type: "updateNode", key: "M1", patch: { capacity: 5, name: "Plant", key: "X", type: "retailer" } });
    const m = s.nodes.find((n) => n.key === "M1")!;
    expect(m).toMatchObject({ capacity: 5, name: "Plant", type: "manufacturer" });
    expect(keys(s)).not.toContain("X");
  });
});

describe("layout", () => {
  it("moving a node changes only that node's position", () => {
    const s0 = sample();
    const s = reducer(s0, { type: "moveNode", key: "W1", x: 333, y: 444 });
    expect(s.nodes.find((n) => n.key === "W1")).toMatchObject({ x: 333, y: 444 });
    expect(s.nodes.filter((n) => n.key !== "W1")).toEqual(s0.nodes.filter((n) => n.key !== "W1"));
  });

  it("places nodes that have no position and keeps the ones that do", () => {
    const placed = autoLayout([{ key: "S1", name: "a", type: "supplier", x: 5, y: 6 }, { key: "S2", name: "b", type: "supplier" }, { key: "R1", name: "c", type: "retailer" }]);
    expect(placed[0]).toMatchObject({ x: 5, y: 6 });
    expect(placed[1]).toMatchObject(slot("supplier", 1));
    expect(placed[2]).toMatchObject(slot("retailer", 0));
  });

  it("the auto-layout action re-flows everything into tier columns", () => {
    const s = reducer(reducer(sample(), { type: "moveNode", key: "S1", x: 999, y: 999 }), { type: "autoLayout" });
    expect(s.nodes.find((n) => n.key === "S1")).toMatchObject(slot("supplier", 0));
  });
});

describe("dirty tracking and the save payload", () => {
  it("is clean after load, dirty after an edit, and clean again when the edit is undone by hand", () => {
    const s = sample();
    expect(isDirty(s)).toBe(false);
    const edited = reducer(s, { type: "updateNode", key: "M1", patch: { capacity: 1 } });
    expect(isDirty(edited)).toBe(true);
    const back = reducer(edited, { type: "updateNode", key: "M1", patch: { capacity: s.nodes.find((n) => n.key === "M1")!.capacity } });
    expect(isDirty(back)).toBe(false);
  });

  it("treats renaming, moving, connecting and adding as changes, and selecting as not", () => {
    const s = sample();
    expect(isDirty(reducer(s, { type: "setName", name: "other" }))).toBe(true);
    expect(isDirty(reducer(s, { type: "moveNode", key: "S1", x: 1, y: 2 }))).toBe(true);
    expect(isDirty(reducer(s, { type: "addNode", nodeType: "supplier" }))).toBe(true);
    expect(isDirty(reducer(s, { type: "disconnect", id: "S1>M1" }))).toBe(true);
    expect(isDirty(reducer(s, { type: "select", selection: { kind: "node", key: "S1" } }))).toBe(false);
  });

  it("a successful save becomes the new baseline", () => {
    const edited = reducer(sample(), { type: "setName", name: "Saved as" });
    const saved = reducer(edited, { type: "saved", network: { ...fx.network, name: "Saved as" } });
    expect(isDirty(saved)).toBe(false);
    expect(saved.name).toBe("Saved as");
  });

  it("builds a payload the API accepts: trimmed name, rounded positions, no UI state, draft flag only on request", () => {
    let s = reducer(sample(), { type: "setName", name: "  My net  " });
    s = reducer(s, { type: "moveNode", key: "S1", x: 10.6, y: 20.4 });
    const p = toPayload(s);
    expect(p.name).toBe("My net");
    expect(p.nodes.find((n) => n.key === "S1")).toMatchObject({ x: 11, y: 20 });
    expect(Object.keys(p).sort()).toEqual(["description", "lanes", "name", "nodes"]);
    expect(toPayload(s, true).allow_incomplete).toBe(true);
    expect(p.nodes).toHaveLength(s.nodes.length);
  });

  it("round-trips the sample network: load -> payload keeps every node and lane field", () => {
    const p = toPayload(sample());
    expect(p.lanes).toEqual(fx.network.lanes.map((l) => ({ ...DEFAULT_LANE, ...l })));       // stored lanes may omit defaulted fields: the form shows the real defaults
    for (const n of fx.network.nodes) expect(p.nodes.find((x) => x.key === n.key)).toMatchObject(
      Object.fromEntries(Object.entries(n).filter(([k]) => k !== "x" && k !== "y")));
  });

  it("loading never mutates the network object it was given", () => {
    const n = structuredClone(fx.network) as Network;
    const copy = structuredClone(n);
    reducer(fromNetwork(n), { type: "deleteNode", key: "M1" });
    expect(n).toEqual(copy);
  });
});
