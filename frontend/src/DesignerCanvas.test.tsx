import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Root from "./Root";
import { FakeBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";
import { mockModule, rf } from "./test/mockReactFlow";

vi.mock("@xyflow/react", async (orig) => mockModule(await orig<Record<string, unknown>>()));

const history = () => new FakeBackend().withHistory().install();
async function open(hash: string, b: FakeBackend) {
  window.location.hash = hash;
  const user = userEvent.setup();
  render(<Root />);
  return { user, b };
}
const tab = (name: "Forms" | "Canvas") => screen.getByRole("tab", { name });
const nodeButton = (key: string) => within(document.querySelector(".nodelist") as HTMLElement).getByRole("button", { name: new RegExp(`^${key} `) });
const goCanvas = async (user: ReturnType<typeof userEvent.setup>) => { await user.click(tab("Canvas")); await rfReady(); };
const rfReady = () => screen.findByTestId("rf", undefined, { timeout: 8000 });     // the first load of the lazy chunk can be slow
const move = (id: string, x: number, y: number) => act(() => rf.props.onNodesChange([{ type: "position", id, position: { x, y }, dragging: true }]));

beforeEach(() => { window.location.hash = ""; });

describe("canvas view of the designer", () => {
  it("is a second view of the same network: tabs, lazy-loaded, forms stay the default", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    expect(tab("Forms")).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByTestId("rf")).not.toBeInTheDocument();
    await goCanvas(user);
    expect(tab("Canvas")).toHaveAttribute("aria-selected", "true");
    expect(screen.getAllByTestId(/^node-/)).toHaveLength(10);
    expect(screen.getByRole("tabpanel")).toHaveAttribute("id", "panel-canvas");
    expect(screen.queryByText("Connections")).not.toBeInTheDocument();                // the forms panel is not shown at the same time
  });

  it("remembers the view in the address (without creating history or tripping the unsaved-changes guard)", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await goCanvas(user);
    expect(window.location.hash).toBe("#/networks/1?view=canvas");
    await user.click(tab("Forms"));
    expect(window.location.hash).toBe("#/networks/1");
  });

  it("opens straight on the canvas when the address says so", async () => {
    await open("#/networks/1?view=canvas", history());
    expect(await rfReady()).toBeInTheDocument();
  });

  it("the tabs work with the arrow keys", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    tab("Forms").focus();
    await user.keyboard("{ArrowRight}");
    expect(tab("Canvas")).toHaveAttribute("aria-selected", "true");
    expect(tab("Canvas")).toHaveFocus();
    await user.keyboard("{ArrowLeft}");
    expect(tab("Forms")).toHaveAttribute("aria-selected", "true");
  });
});

describe("one state, two editors", () => {
  it("edits made in the forms appear on the canvas, and edits made on the canvas appear in the forms", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(nodeButton("M1"));
    const name = screen.getByLabelText("Name", { exact: true });
    await user.clear(name);
    await user.type(name, "Plant X");
    await goCanvas(user);
    expect(screen.getByTestId("node-M1")).toHaveTextContent("Plant X");                 // forms -> canvas

    move("M1", 500, 40);
    expect(screen.getByTestId("node-M1")).toHaveAttribute("data-x", "500");
    await user.click(tab("Forms"));
    expect(screen.getByLabelText("Name", { exact: true })).toHaveValue("Plant X");     // the edit survived the view change
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    await user.click(nodeButton("M1"));
    await user.click(screen.getByText("Canvas position"));
    expect(screen.getByLabelText(/^Canvas position X/)).toHaveValue(500);              // canvas -> forms
    expect(screen.getByLabelText(/^Canvas position Y/)).toHaveValue(40);
  });

  it("a connection added in the forms is on the canvas; one added on the canvas is in the forms table", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.selectOptions(screen.getByLabelText("From (supplies)"), "S1");
    await user.selectOptions(screen.getByLabelText("To (receives)"), "W1");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await goCanvas(user);
    expect(screen.getByTestId("edge-S1>W1")).toBeInTheDocument();
    act(() => rf.props.onConnect({ source: "S2", target: "W1" }));
    await user.click(tab("Forms"));
    expect(screen.getByRole("button", { name: "S2 → W1" })).toBeInTheDocument();
    expect(screen.getByLabelText("Lead time (days) for S2 to W1")).toHaveValue(2);
  });

  it("selection is shared: choosing a node in the forms selects it on the canvas and opens its details", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(nodeButton("R3"));
    await goCanvas(user);
    expect(screen.getByTestId("node-R3")).toHaveAttribute("data-selected", "true");
    const side = within(screen.getByRole("complementary", { name: "Details of the selection" }));
    expect(side.getByRole("heading", { name: "R3 · Retailer" })).toBeInTheDocument();
    expect(side.getByLabelText(/^Average daily demand/)).toBeInTheDocument();
  });

  it("selecting a connection on the canvas shows its editor; editing it updates the canvas label data", async () => {
    const { user } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    act(() => rf.props.onEdgesChange([{ type: "select", id: "S1>M1", selected: true }]));
    const side = within(screen.getByRole("complementary", { name: "Details of the selection" }));
    expect(side.getByRole("heading", { name: "S1 → M1" })).toBeInTheDocument();
    const lead = side.getByLabelText(/^Lead time/);
    await user.clear(lead);
    await user.type(lead, "9");
    expect(rf.props.edges.find((e: any) => e.id === "S1>M1").data.lead_time).toBe(9);
    expect(screen.getByTestId("edge-S1>M1")).toHaveTextContent(/lead time 9 days/);
    await user.click(side.getByRole("button", { name: /Remove connection S1 → M1/ }));
    expect(screen.queryByTestId("edge-S1>M1")).not.toBeInTheDocument();
    expect(side.getByText(/Select a node or a connection/)).toBeInTheDocument();
  });

  it("the details panel has numeric position fields (the non-pointer way to place a node)", async () => {
    const { user } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    act(() => rf.props.onNodesChange([{ type: "select", id: "W1", selected: true }]));
    const side = within(screen.getByRole("complementary", { name: "Details of the selection" }));
    await user.click(side.getByText("Canvas position"));
    const x = side.getByLabelText(/^Canvas position X/);
    await user.clear(x);
    await user.type(x, "250");
    expect(screen.getByTestId("node-W1")).toHaveAttribute("data-x", "250");
    await user.clear(x);
    await user.type(x, "9999999");
    expect(side.getByText(/at most 1000000/)).toBeInTheDocument();
    expect(screen.getByTestId("node-W1")).not.toHaveAttribute("data-x", "9999999");   // an out-of-range value never reaches the state
    expect(screen.getByTestId("node-W1")).toHaveAttribute("data-x", "999999");        // (the last valid keystroke stays)
  });
});

describe("layout is saved with the network", () => {
  it("moving a node marks the network changed and sends the new x/y on save; the layout survives a reopen", async () => {
    const { user, b } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    expect(screen.getByText(/^Saved /)).toBeInTheDocument();
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();             // opening does not change anything
    move("W1", 321, 123);
    expect(await screen.findByText("Unsaved changes")).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Save changes" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    expect(await screen.findByText(/^Saved at /)).toBeInTheDocument();
    const [put] = b.callsTo("PUT", /\/api\/networks\/1$/);
    expect(put.body.nodes.find((n: any) => n.key === "W1")).toMatchObject({ x: 321, y: 123 });
    expect(put.body.nodes.every((n: any) => Number.isInteger(n.x) && Number.isInteger(n.y))).toBe(true);
    expect(b.networks[0].nodes.find((n: any) => n.key === "W1")).toMatchObject({ x: 321, y: 123 });

    window.location.hash = "#/networks"; window.location.hash = "#/networks/1?view=canvas";        // reopen
    await waitFor(() => expect(screen.getByTestId("node-W1")).toHaveAttribute("data-x", "321"));
    expect(screen.getByTestId("node-W1")).toHaveAttribute("data-y", "123");
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
  });

  it("moving a node does not re-run validation (positions are not structure)", async () => {
    const { b } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    await waitFor(() => expect(b.callsTo("POST", /\/networks\/validate$/)).toHaveLength(1));
    move("W1", 1, 1); move("W1", 2, 2);
    await new Promise((r) => setTimeout(r, 450));                                        // longer than the debounce
    expect(b.callsTo("POST", /\/networks\/validate$/)).toHaveLength(1);
  });

  it("unsaved moves trigger the usual leave-confirmation", async () => {
    const { user } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    move("S1", 10, 10);
    await user.click(screen.getByRole("link", { name: "Archived" }));
    expect(screen.getByRole("alertdialog", { name: "Leave without saving?" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Stay and keep editing/ }));
    expect(screen.getByTestId("node-S1")).toHaveAttribute("data-x", "10");
  });

  it("moving a node back to where it was clears the changed state", async () => {
    await open("#/networks/1?view=canvas", history());
    await rfReady();
    const { x, y } = screen.getByTestId("node-S1").dataset;
    move("S1", 1000, 1000);
    expect(await screen.findByText("Unsaved changes")).toBeInTheDocument();
    move("S1", Number(x), Number(y));
    await waitFor(() => expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument());
  });

  it("a network saved without positions opens with a layout and is not 'changed'", async () => {
    const b = history();
    b.networks[0].nodes = b.networks[0].nodes.map(({ x: _x, y: _y, ...n }) => n);
    await open("#/networks/1?view=canvas", b);
    await rfReady();
    for (const n of screen.getAllByTestId(/^node-/)) expect(Number.isFinite(Number(n.dataset.x))).toBe(true);
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
  });
});

describe("deleting from the canvas", () => {
  it("a node with connections is confirmed first, listing the connections; cancelling keeps everything", async () => {
    const { user } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    await act(async () => { await rf.props.onBeforeDelete({ nodes: [{ id: "M1" }], edges: [{ id: "S1>M1" }, { id: "S2>M1" }, { id: "M1>W1" }] }); });
    const dlg = within(await screen.findByRole("alertdialog"));
    for (const l of ["S1 → M1", "S2 → M1", "M1 → W1"]) expect(dlg.getByText(l)).toBeInTheDocument();
    await user.click(dlg.getByRole("button", { name: "Cancel" }));
    expect(screen.getByTestId("node-M1")).toBeInTheDocument();
    expect(screen.getByTestId("edge-S1>M1")).toBeInTheDocument();                     // the attached lanes were NOT removed ahead of the confirmation
    await act(async () => { await rf.props.onBeforeDelete({ nodes: [{ id: "M1" }], edges: [{ id: "S1>M1" }, { id: "S2>M1" }, { id: "M1>W1" }] }); });
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: /Delete M1 and 3 connections/ }));
    expect(screen.queryByTestId("node-M1")).not.toBeInTheDocument();
    expect(screen.queryByTestId("edge-S1>M1")).not.toBeInTheDocument();
    expect(screen.queryByTestId("edge-M1>W1")).not.toBeInTheDocument();
    expect(screen.getByTestId("node-S1")).toBeInTheDocument();
  });

  it("a lone connection is removed at once; an unconnected node needs no confirmation", async () => {
    const { user } = await open("#/networks/new?view=canvas", new FakeBackend().install());
    await rfReady();
    await user.click(screen.getByRole("button", { name: "Add Supplier" }));
    await user.click(screen.getByRole("button", { name: "Add Retailer" }));
    act(() => rf.props.onConnect({ source: "S1", target: "R1" }));
    expect(screen.getByTestId("edge-S1>R1")).toBeInTheDocument();
    await act(async () => { await rf.props.onBeforeDelete({ nodes: [], edges: [{ id: "S1>R1" }] }); });
    expect(screen.queryByTestId("edge-S1>R1")).not.toBeInTheDocument();
    await act(async () => { await rf.props.onBeforeDelete({ nodes: [{ id: "R1" }], edges: [] }); });
    expect(screen.queryByTestId("node-R1")).not.toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("the node's Delete button in the details panel uses the same confirmation", async () => {
    const { user } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    act(() => rf.props.onNodesChange([{ type: "select", id: "W1", selected: true }]));
    await user.click(screen.getByRole("button", { name: "Delete W1" }));
    expect(within(await screen.findByRole("alertdialog")).getByText("W1 → D1")).toBeInTheDocument();
  });
});

describe("building on the canvas from nothing", () => {
  it("adds nodes (click or drop position), connects them and saves a runnable network with positions", async () => {
    const { user, b } = await open("#/networks/new?view=canvas", new FakeBackend().install());
    await rfReady();
    expect(screen.getByText("An empty canvas")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add Supplier" }));
    expect(screen.queryByText("An empty canvas")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add Retailer" }));
    act(() => rf.props.onConnect({ source: "S1", target: "R1" }));
    const save = await screen.findByRole("button", { name: "Save network" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await screen.findByRole("heading", { name: "Edit network" });
    const [post] = b.callsTo("POST", /\/api\/networks$/);
    expect(post.body.nodes.map((n: any) => n.key)).toEqual(["S1", "R1"]);
    expect(post.body.lanes).toEqual([{ source: "S1", target: "R1", lead_time: 2, unit_cost: 0.5, capacity: 10000 }]);
    expect(post.body.nodes.every((n: any) => typeof n.x === "number" && typeof n.y === "number")).toBe(true);
    expect(fx.network.ready).toBe(true);
  });
});

describe("small screens", () => {
  it("the details panel is a drawer: closed until something is selected, closable with a button", async () => {
    const { user } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    const side = screen.getByLabelText("Details of the selection");
    expect(side.className).not.toContain("open");
    act(() => rf.props.onNodesChange([{ type: "select", id: "W1", selected: true }]));
    expect(side.className).toContain("open");
    await user.click(within(side).getByRole("button", { name: "Close details" }));
    expect(side.className).not.toContain("open");
  });
});

describe("leaving the canvas view by archiving", () => {
  it("archiving from an address that carries the view shows the archived (read-only) page, not the stale editor", async () => {
    const { user, b } = await open("#/networks/1?view=canvas", history());
    await rfReady();
    await user.click(screen.getByRole("button", { name: "Delete network…" }));
    await user.click(await within(await screen.findByRole("alertdialog", { name: /^Archive “/ })).findByRole("button", { name: "Archive network" }));
    expect(await screen.findByText(/It is read-only: it cannot be edited or simulated/)).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Canvas" })).not.toBeInTheDocument();
    expect(b.networks[0].archived).toBe(true);
  });
});
