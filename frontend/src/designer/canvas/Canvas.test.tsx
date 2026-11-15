import { act, createEvent, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useReducer } from "react";
import { describe, expect, it, vi } from "vitest";
import type { Issue } from "../../api";
import { blankState, DesignerState, fromNetwork, reducer } from "../../designerReducer";
import { fx } from "../../test/fixtures";
import { mockModule, rf } from "../../test/mockReactFlow";
import Canvas, { DND_TYPE } from "./Canvas";
import LaneEdge from "./LaneEdge";
import SupplyNode from "./SupplyNode";

vi.mock("@xyflow/react", async (orig) => mockModule(await orig<Record<string, unknown>>()));

/** The canvas wired to the real designer reducer, exactly like the designer page does it. */
let current: DesignerState;
let send: (a: Parameters<typeof reducer>[1]) => void;
function Harness({ initial, issues = [], onRequestDelete = () => undefined, onAdd }: {
  initial: DesignerState; issues?: Issue[]; onRequestDelete?: (r: { nodes: string[]; lanes: string[] }) => void; onAdd?: (t: any, at?: any) => void;
}) {
  const [state, dispatch] = useReducer(reducer, initial);
  current = state; send = dispatch;
  return <Canvas state={state} dispatch={dispatch} issues={issues} onRequestDelete={onRequestDelete}
    onAdd={onAdd ?? ((t, at) => dispatch({ type: "addNode", nodeType: t, at }))} />;
}
const sample = () => fromNetwork(structuredClone(fx.network));
const change = (...c: any[]) => act(() => rf.props.onNodesChange(c));

describe("custom node", () => {
  const props = (node: any, extra: any = {}) => ({ data: { node, errors: 0, warnings: 0, ...extra }, selected: false } as any);
  const render1 = (node: any, extra?: any) => render(<SupplyNode {...props(node, extra)} />);
  const supplier = { key: "S1", name: "PrimeParts Co", type: "supplier", reliability: 0.95, capacity: 200 };

  it("shows key, name, tier and only the facts that apply", () => {
    render1(supplier);
    expect(screen.getByText("S1")).toBeInTheDocument();
    expect(screen.getByText("PrimeParts Co")).toBeInTheDocument();
    expect(screen.getByText("Supplier")).toBeInTheDocument();
    expect(screen.getByText("95% on time")).toBeInTheDocument();
    expect(screen.getByText("capacity 200/day")).toBeInTheDocument();
    expect(screen.queryByText(/demand|stock/)).not.toBeInTheDocument();
  });

  it("retailers show demand, not capacity", () => {
    render1({ key: "R1", name: "Store", type: "retailer", demand_mean: 18, initial_inventory: 60 });
    expect(screen.getByText("demand 18/day")).toBeInTheDocument();
    expect(screen.queryByText(/capacity/)).not.toBeInTheDocument();
  });

  it("suppliers can only send and retailers can only receive; middle tiers do both", () => {
    const { unmount } = render1(supplier);
    expect(screen.getAllByTestId(/^handle-/).map((h) => h.dataset.testid)).toEqual(["handle-source"]);
    unmount();
    const r = render1({ key: "R1", name: "s", type: "retailer" });
    expect(screen.getAllByTestId(/^handle-/).map((h) => h.dataset.testid)).toEqual(["handle-target"]);
    r.unmount();
    render1({ key: "M1", name: "m", type: "manufacturer" });
    expect(screen.getAllByTestId(/^handle-/).map((h) => h.dataset.testid).sort()).toEqual(["handle-source", "handle-target"]);
  });

  it("flags problems with a count (errors win over warnings) and marks selection", () => {
    const { container, rerender } = render1(supplier, { errors: 2, warnings: 1 });
    expect(screen.getByTitle("2 errors")).toHaveTextContent("⚠ 2");
    rerender(<SupplyNode {...props(supplier, { errors: 0, warnings: 3 })} />);
    expect(screen.getByTitle("3 warnings")).toHaveTextContent("! 3");
    expect(container.querySelector(".sn")!.className).not.toContain("selected");
    rerender(<SupplyNode {...({ ...props(supplier), selected: true } as any)} />);
    expect(container.querySelector(".sn")!.className).toContain("selected");
  });

  it("each tier has its own colour and a text label (colour is never the only cue)", () => {
    const colours = new Set<string>();
    for (const type of ["supplier", "manufacturer", "warehouse", "distributor", "retailer"]) {
      const { container, unmount } = render1({ key: "X", name: "n", type });
      colours.add((container.querySelector(".sn") as HTMLElement).style.borderLeftColor);
      expect(screen.getByText(type[0].toUpperCase() + type.slice(1))).toBeInTheDocument();
      unmount();
    }
    expect(colours.size).toBe(5);
  });
});

describe("custom edge", () => {
  const edge = (o: any = {}) => render(<svg><LaneEdge {...({ id: "S1>M1", sourceX: 0, sourceY: 0, targetX: 10, targetY: 10, sourcePosition: "right", targetPosition: "left",
    markerEnd: "url(#arrow)", selected: false, data: { lead_time: 3, unit_cost: 0.5, capacity: 100, problem: false }, ...o } as any)} /></svg>);

  it("draws the lane with an arrowhead and labels it with lead time and cost", () => {
    edge();
    expect(screen.getByTestId("edge-path")).toHaveAttribute("data-marker", "arrow");
    expect(screen.getByTestId("edge-labels")).toHaveTextContent("3d · 0.5");
  });
  it("shows selection and problems", () => {
    edge({ selected: true, data: { lead_time: 1, unit_cost: 2, capacity: 3, problem: true } });
    expect(screen.getByTestId("edge-path").getAttribute("class")).toMatch(/selected/);
    expect(screen.getByTestId("edge-path").getAttribute("class")).toMatch(/problem/);
    expect(document.querySelector(".lane-label")).toHaveClass("selected");
  });
});

describe("canvas reads everything from the designer state", () => {
  it("shows one node per node and one edge per lane, with accessible names", () => {
    render(<Harness initial={sample()} />);
    expect(screen.getAllByTestId(/^node-/)).toHaveLength(10);
    expect(screen.getAllByTestId(/^edge-S|^edge-[MWD]/)).toHaveLength(9);
    expect(screen.getByTestId("node-S1")).toHaveAccessibleName(/^S1, PrimeParts Co, Supplier\. 95% on time, capacity 200\/day/);
    expect(screen.getByTestId("edge-S1>M1")).toHaveTextContent(/S1 supplies M1, lead time 3 days/);
  });

  it("uses the saved positions and gives every node a position", () => {
    const s = sample();
    s.nodes[0] = { ...s.nodes[0], x: 123, y: 45 };
    render(<Harness initial={s} />);
    expect(screen.getByTestId("node-S1")).toHaveAttribute("data-x", "123");
    expect(screen.getByTestId("node-S1")).toHaveAttribute("data-y", "45");
    for (const n of screen.getAllByTestId(/^node-/)) expect(Number.isFinite(Number(n.dataset.x))).toBe(true);
  });

  it("form-side changes appear on the canvas: rename, field edit, new lane, delete node", () => {
    render(<Harness initial={sample()} />);
    act(() => send({ type: "updateNode", key: "M1", patch: { name: "Renamed plant" } }));
    expect(screen.getByTestId("node-M1")).toHaveTextContent("Renamed plant");
    act(() => send({ type: "updateNode", key: "W1", patch: { initial_inventory: 777 } }));
    expect(screen.getByTestId("node-W1")).toHaveAccessibleName(/stock 777/);
    act(() => send({ type: "connect", source: "S1", target: "W1" }));
    expect(screen.getByTestId("edge-S1>W1")).toBeInTheDocument();
    act(() => send({ type: "renameKey", key: "M1", newKey: "PLANT" }));
    expect(screen.getByTestId("node-PLANT")).toBeInTheDocument();
    expect(screen.getByTestId("edge-S1>PLANT")).toBeInTheDocument();
    expect(screen.queryByTestId("node-M1")).not.toBeInTheDocument();
    act(() => send({ type: "deleteNode", key: "PLANT" }));
    expect(screen.queryByTestId("node-PLANT")).not.toBeInTheDocument();
    expect(screen.queryByTestId("edge-S1>PLANT")).not.toBeInTheDocument();
    expect(screen.queryByTestId("edge-PLANT>W1")).not.toBeInTheDocument();
  });

  it("selection from the forms is shown on the canvas, and canvas selection reaches the state", () => {
    render(<Harness initial={sample()} />);
    act(() => send({ type: "select", selection: { kind: "node", key: "W1" } }));
    expect(screen.getByTestId("node-W1")).toHaveAttribute("data-selected", "true");
    expect(screen.getByTestId("node-S1")).toHaveAttribute("data-selected", "false");
    act(() => send({ type: "select", selection: { kind: "lane", id: "W1>D1" } }));
    expect(screen.getByTestId("edge-W1>D1")).toHaveAttribute("data-selected", "true");
    change({ type: "select", id: "R2", selected: true });
    expect(current.selected).toEqual({ kind: "node", key: "R2" });
    act(() => rf.props.onEdgesChange([{ type: "select", id: "D1>R1", selected: true }]));
    expect(current.selected).toEqual({ kind: "lane", id: "D1>R1" });
    act(() => rf.props.onPaneClick());
    expect(current.selected).toBeNull();
  });

  it("marks nodes and lanes that have validation problems", () => {
    const issues: Issue[] = [{ severity: "error", code: "x", message: "m", stage: "structure", node: "S1", lane: null, field: null },
      { severity: "warning", code: "y", message: "m", stage: null, node: null, lane: ["S1", "M1"], field: null }];
    render(<Harness initial={sample()} issues={issues} />);
    expect(screen.getByTestId("node-S1")).toHaveAccessibleName(/1 problem/);
    expect(rf.props.nodes.find((n: any) => n.id === "S1").data.errors).toBe(1);
    expect(screen.getByTestId("edge-S1>M1")).toHaveAttribute("data-problem", "true");
    expect(screen.getByTestId("edge-S2>M1")).toHaveAttribute("data-problem", "false");
  });

  it("shows instructions on an empty canvas and none otherwise; a minimap only when it helps", () => {
    const { unmount } = render(<Harness initial={blankState()} />);
    expect(screen.getByText("An empty canvas")).toBeInTheDocument();
    expect(screen.queryByTestId("minimap")).not.toBeInTheDocument();
    unmount();
    render(<Harness initial={sample()} />);
    expect(screen.queryByText("An empty canvas")).not.toBeInTheDocument();
    expect(screen.getByTestId("minimap")).toBeInTheDocument();
  });
});

describe("moving nodes", () => {
  it("a position change from the canvas updates the node's saved position (rounded) and nothing else", () => {
    render(<Harness initial={sample()} />);
    const before = current.nodes.find((n) => n.key === "W1")!;
    change({ type: "position", id: "W1", position: { x: 310.6, y: 99.4 }, dragging: true });
    const after = current.nodes.find((n) => n.key === "W1")!;
    expect(after).toMatchObject({ x: 311, y: 99 });
    expect({ ...after, x: 0, y: 0 }).toEqual({ ...before, x: 0, y: 0 });
    expect(current.lanes).toEqual(sample().lanes);
    expect(screen.getByTestId("node-W1")).toHaveAttribute("data-x", "311");
  });

  it("measured sizes are a rendering cache and never change the network", () => {
    render(<Harness initial={sample()} />);
    const before = JSON.stringify(current);
    change({ type: "dimensions", id: "S1", dimensions: { width: 190, height: 96 } });
    expect(JSON.stringify(current)).toBe(before);
    expect(rf.props.nodes.find((n: any) => n.id === "S1").measured).toEqual({ width: 190, height: 96 });
  });

  it("ignores removals proposed by the library (deletion goes through confirmation)", () => {
    render(<Harness initial={sample()} />);
    change({ type: "remove", id: "S1" });
    expect(current.nodes.some((n) => n.key === "S1")).toBe(true);
  });
});

describe("connecting", () => {
  it("a valid drag creates the lane through the shared reducer and selects it", () => {
    render(<Harness initial={sample()} />);
    expect(rf.props.isValidConnection({ source: "S1", target: "W1" })).toBe(true);
    act(() => rf.props.onConnect({ source: "S1", target: "W1" }));
    expect(current.lanes.at(-1)).toMatchObject({ source: "S1", target: "W1", lead_time: 2, unit_cost: 0.5, capacity: 10000 });
    expect(current.selected).toEqual({ kind: "lane", id: "S1>W1" });
    expect(screen.getByTestId("edge-S1>W1")).toBeInTheDocument();
  });

  it.each([
    ["backwards", "W1", "M1", /lanes flow downstream/],
    ["a duplicate", "S1", "M1", /S1 already supplies M1/],
    ["to itself", "M1", "M1", /cannot supply itself/],
  ])("refuses %s, says why, and adds nothing", (_n, source, target, reason) => {
    render(<Harness initial={sample()} />);
    const lanes = current.lanes.length;
    expect(rf.props.isValidConnection({ source, target })).toBe(false);
    act(() => rf.props.onConnectEnd({}, { isValid: false, fromNode: { id: source }, toNode: { id: target } }));
    expect(screen.getByRole("status")).toHaveTextContent(new RegExp(`Cannot connect ${source} → ${target}`));
    expect(screen.getByRole("status")).toHaveTextContent(reason);
    expect(current.lanes).toHaveLength(lanes);
  });

  it("dropping on empty space says nothing; a later valid connection clears the message", () => {
    render(<Harness initial={sample()} />);
    act(() => rf.props.onConnectEnd({}, { isValid: null, fromNode: { id: "S1" }, toNode: null }));
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    act(() => rf.props.onConnectEnd({}, { isValid: false, fromNode: { id: "W1" }, toNode: { id: "M1" } }));
    expect(screen.getByRole("status")).not.toBeEmptyDOMElement();
    act(() => rf.props.onConnect({ source: "S1", target: "W1" }));
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("even if the library let an invalid connection through, the reducer refuses it", () => {
    render(<Harness initial={sample()} />);
    const lanes = current.lanes.length;
    act(() => rf.props.onConnect({ source: "W1", target: "M1" }));
    expect(current.lanes).toHaveLength(lanes);
  });
});

describe("deleting", () => {
  it("the Delete key is routed to the designer (nothing is removed by the canvas itself)", async () => {
    const onRequestDelete = vi.fn();
    render(<Harness initial={sample()} onRequestDelete={onRequestDelete} />);
    const allowed = await rf.props.onBeforeDelete({ nodes: [{ id: "M1" }], edges: [{ id: "S1>M1" }, { id: "S2>M1" }] });
    expect(allowed).toBe(false);
    expect(onRequestDelete).toHaveBeenCalledWith({ nodes: ["M1"], lanes: ["S1>M1", "S2>M1"] });
    expect(current.nodes.some((n) => n.key === "M1")).toBe(true);
    expect(rf.props.deleteKeyCode).toEqual(["Backspace", "Delete"]);
  });
});

describe("adding nodes", () => {
  it("the toolbar adds a node of each type with a click", async () => {
    const onAdd = vi.fn();
    render(<Harness initial={blankState()} onAdd={onAdd} />);
    const bar = within(screen.getByRole("toolbar", { name: "Canvas tools" }));
    await userEvent.click(bar.getByRole("button", { name: "Add Warehouse" }));
    expect(onAdd).toHaveBeenCalledWith("warehouse");
  });

  it("dropping a palette item places the node where it was dropped (centred on the pointer)", () => {
    const onAdd = vi.fn();
    render(<Harness initial={blankState()} onAdd={onAdd} />);
    const region = screen.getByRole("region", { name: "Network canvas" });
    const drop = createEvent.drop(region, { dataTransfer: { getData: (t: string) => (t === DND_TYPE ? "retailer" : ""), types: [DND_TYPE] } });
    Object.defineProperties(drop, { clientX: { value: 400 }, clientY: { value: 300 } });            // jsdom's drop event carries no coordinates
    fireEvent(region, drop);
    expect(onAdd).toHaveBeenCalledWith("retailer", { x: 305, y: 256 });
  });

  it("ignores drops that are not palette items", () => {
    const onAdd = vi.fn();
    render(<Harness initial={blankState()} onAdd={onAdd} />);
    fireEvent.drop(screen.getByRole("region", { name: "Network canvas" }), { dataTransfer: { getData: () => "something else", types: [] } });
    expect(onAdd).not.toHaveBeenCalled();
  });

  it("an added node with a position keeps it exactly", () => {
    render(<Harness initial={blankState()} />);
    act(() => send({ type: "addNode", nodeType: "supplier", at: { x: 17, y: 29 } }));
    expect(current.nodes[0]).toMatchObject({ key: "S1", x: 17, y: 29 });
  });
});

describe("toolbar", () => {
  it("fit-to-view calls the library; auto-arrange re-flows every node; both explain themselves", async () => {
    render(<Harness initial={sample()} />);
    await userEvent.click(screen.getByRole("button", { name: "Fit to view" }));
    expect(rf.fitView).toHaveBeenCalled();
    change({ type: "position", id: "S1", position: { x: 999, y: 999 } });
    await userEvent.click(screen.getByRole("button", { name: "Auto-arrange" }));
    expect(current.nodes.find((n) => n.key === "S1")!.x).not.toBe(999);
  });

  it("the keyboard help is on the page", () => {
    render(<Harness initial={sample()} />);
    expect(screen.getByText(/Keyboard: Tab to a node, Enter selects it, arrow keys move it/)).toBeInTheDocument();
  });
});
