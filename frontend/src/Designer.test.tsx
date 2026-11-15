import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import Root from "./Root";
import { FakeBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";

const draftValidation = () => ({ issues: fx.networkDraft.issues, ready: false, can_save: false, can_save_draft: true });
const brokenValidation = () => ({ ...structuredClone(fx.validateIssues), can_save: false, can_save_draft: false });

async function open(hash: string, b: FakeBackend) {
  window.location.hash = hash;
  const user = userEvent.setup();
  render(<Root />);
  return { user, b };
}
const history = () => new FakeBackend().withHistory().install();
const empty = () => new FakeBackend().install();
const nodeButton = (key: string) => within(document.querySelector(".nodelist") as HTMLElement).getByRole("button", { name: new RegExp(`^${key} `) });
const addNode = async (user: ReturnType<typeof userEvent.setup>, type: string) => user.click(screen.getByRole("button", { name: `Add ${type}` }));

beforeEach(() => { window.location.hash = ""; });

describe("designer: building a network", () => {
  it("starts empty with guidance, and cannot be saved", async () => {
    const { user } = await open("#/networks/new", empty());
    expect(await screen.findByRole("heading", { name: "New network" })).toBeInTheDocument();
    expect(screen.getByText("An empty network")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Save network$/ })).toBeDisabled();
    expect(screen.getByText("Add at least one node to save.")).toBeInTheDocument();
    await addNode(user, "Supplier");
    expect(screen.queryByText("An empty network")).not.toBeInTheDocument();
  });

  it("adds nodes of every type with generated keys and shows only the fields that matter", async () => {
    const { user } = await open("#/networks/new", empty());
    await screen.findByRole("heading", { name: "New network" });
    for (const t of ["Supplier", "Manufacturer", "Warehouse", "Distributor", "Retailer"]) await addNode(user, t);
    for (const k of ["S1", "M1", "W1", "D1", "R1"]) expect(nodeButton(k)).toBeInTheDocument();
    // the retailer is selected last: demand is offered, capacity is not; engine-specific fields say so
    expect(screen.getByLabelText(/^Average daily demand/)).toHaveValue(18);
    expect(screen.queryByLabelText(/^Capacity/)).not.toBeInTheDocument();
    expect(screen.getAllByText(/classic engine only/).length).toBeGreaterThan(0);
    await user.click(nodeButton("S1"));
    expect(screen.getByLabelText(/^Capacity/)).toHaveValue(200);
    expect(screen.queryByLabelText(/^Average daily demand/)).not.toBeInTheDocument();
    await user.click(nodeButton("M1"));
    expect(screen.getByText(/Advanced \(/)).toBeInTheDocument();
  });

  it("validates through the backend (debounced) and sends the current structure", async () => {
    const { user, b } = await open("#/networks/new", empty());
    await screen.findByRole("heading", { name: "New network" });
    await addNode(user, "Supplier");
    await addNode(user, "Manufacturer");
    await waitFor(() => expect(b.callsTo("POST", /\/networks\/validate$/)).toHaveLength(1));         // two quick edits, one request
    const call = b.callsTo("POST", /\/networks\/validate$/)[0];
    expect(call.body.nodes.map((n: any) => n.key)).toEqual(["S1", "M1"]);
    expect(call.body.lanes).toEqual([]);
    expect(await screen.findByText("Ready to simulate", { selector: ".status-line" })).toBeInTheDocument();
  });

  it("saves a complete network as-is and moves to its own page", async () => {
    const { user, b } = await open("#/networks/new", empty());
    await screen.findByRole("heading", { name: "New network" });
    await user.clear(screen.getByLabelText("Network name"));
    await user.type(screen.getByLabelText("Network name"), "My chain");
    await addNode(user, "Supplier");
    const save = await screen.findByRole("button", { name: "Save network" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await screen.findByRole("heading", { name: "Edit network" });
    const [post] = b.callsTo("POST", /\/api\/networks$/);
    expect(post.body.name).toBe("My chain");
    expect(post.body.allow_incomplete).toBeUndefined();
    expect(post.body.nodes[0]).toMatchObject({ key: "S1", type: "supplier" });
    expect(window.location.hash).toBe(`#/networks/${b.networks[0].id}`);
    expect(await screen.findByText(/“My chain” saved\./)).toBeInTheDocument();
  });

  it("offers 'Save as draft' (and sends allow_incomplete) only when the network is incomplete", async () => {
    const b = empty();
    b.validation = draftValidation();
    const { user } = await open("#/networks/new", b);
    await screen.findByRole("heading", { name: "New network" });
    await addNode(user, "Supplier");
    const save = await screen.findByRole("button", { name: "Save as draft" });
    await waitFor(() => expect(save).toBeEnabled());
    expect(screen.getByText(/Incomplete networks can be saved as drafts/)).toBeInTheDocument();
    await user.click(save);
    await screen.findByRole("heading", { name: "Edit network" });
    expect(b.callsTo("POST", /\/api\/networks$/)[0].body.allow_incomplete).toBe(true);
    expect(b.networks[0].ready).toBe(false);
    expect(await screen.findByText(/saved as a draft/)).toBeInTheDocument();
  });

  it("does not offer to save a network the backend says is invalid, and explains what to fix", async () => {
    const b = empty();
    b.validation = brokenValidation();
    const { user } = await open("#/networks/new", b);
    await screen.findByRole("heading", { name: "New network" });
    await addNode(user, "Supplier");
    await screen.findByText(/Cannot be saved yet/, { selector: ".status-line" });
    expect(screen.getByRole("button", { name: "Save network" })).toBeDisabled();
    expect(screen.getByText(/Fix the errors listed under/)).toBeInTheDocument();
    const panel = within(screen.getByRole("region", { name: "Validation" }));
    expect(panel.getByRole("heading", { name: /Must be fixed before saving/ })).toBeInTheDocument();
    expect(panel.getByText(/capacity: Input should be greater than or equal to 0/)).toBeInTheDocument();
    expect(panel.getByRole("heading", { name: /Incomplete/ })).toBeInTheDocument();
    expect(panel.getByRole("heading", { name: /Warnings/ })).toBeInTheDocument();
    expect(b.callsTo("POST", /\/api\/networks$/)).toHaveLength(0);
  });

  it("'Show' on an issue selects the node it is about", async () => {
    const b = empty();
    b.validation = brokenValidation();
    const { user } = await open("#/networks/new", b);
    await screen.findByRole("heading", { name: "New network" });
    await addNode(user, "Supplier");
    await addNode(user, "Retailer");                                   // R1 is selected now
    const panel = within(await screen.findByRole("region", { name: "Validation" }));
    await user.click((await panel.findAllByRole("button", { name: "Show S1" }))[0]);
    expect(await screen.findByRole("heading", { name: "S1 · Supplier" })).toBeInTheDocument();
  });

  it("shows the server's refusal when saving fails, and keeps the work", async () => {
    const b = empty();
    b.on("POST", /\/api\/networks$/, { status: 422, json: { detail: { errors: ["node 'S1': something the backend dislikes"] } } });
    const { user } = await open("#/networks/new", b);
    await screen.findByRole("heading", { name: "New network" });
    await addNode(user, "Supplier");
    const save = await screen.findByRole("button", { name: "Save network" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    expect(await screen.findByRole("alert")).toHaveTextContent("something the backend dislikes");
    expect(nodeButton("S1")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "New network" })).toBeInTheDocument();
  });

  it("copes with the validation service failing", async () => {
    const b = empty();
    b.on("POST", /\/networks\/validate$/, { status: 500, text: "boom" });
    const { user } = await open("#/networks/new", b);
    await screen.findByRole("heading", { name: "New network" });
    await addNode(user, "Supplier");
    expect(await screen.findByText(/Could not validate/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save network" })).toBeDisabled();
  });
});

describe("designer: connections", () => {
  async function twoNodes() {
    const ctx = await open("#/networks/new", empty());
    await screen.findByRole("heading", { name: "New network" });
    await addNode(ctx.user, "Supplier");
    await addNode(ctx.user, "Manufacturer");
    return ctx;
  }
  const pick = async (user: ReturnType<typeof userEvent.setup>, from: string, to: string) => {
    await user.selectOptions(screen.getByLabelText("From (supplies)"), from);
    await user.selectOptions(screen.getByLabelText("To (receives)"), to);
  };

  it("creates a directed connection with lead time, cost and capacity and shows its direction", async () => {
    const { user } = await twoNodes();
    await pick(user, "S1", "M1");
    await user.clear(screen.getByLabelText(/^Lead time/));
    await user.type(screen.getByLabelText(/^Lead time/), "4");
    expect(screen.getByText("S1 will supply M1.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    const row = within(screen.getByRole("button", { name: "S1 → M1" }).closest("tr")!);
    expect(row.getByLabelText(/^Lead time/)).toHaveValue(4);
    expect(row.getByLabelText(/^Shipping cost/)).toHaveValue(0.5);
    expect(row.getByLabelText(/^Lane capacity/)).toHaveValue(10000);
    expect(row.getByText("PrimeParts Co".replace("PrimeParts Co", "Supplier 1"), { exact: false })).toBeInTheDocument();
  });

  it("refuses duplicate, backwards and self connections with the reason", async () => {
    const { user } = await twoNodes();
    await pick(user, "S1", "M1");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await pick(user, "S1", "M1");
    expect(screen.getByText("S1 already supplies M1")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add connection" })).toBeDisabled();
    await pick(user, "M1", "S1");
    expect(screen.getByText(/lanes flow downstream/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add connection" })).toBeDisabled();
    await pick(user, "S1", "S1");
    expect(screen.getByText("a node cannot supply itself")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Remove connection/ })).toHaveLength(1);
  });

  it("edits a lane, rejects a bad value inline, and removes a lane", async () => {
    const { user } = await twoNodes();
    await pick(user, "S1", "M1");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    const cap = screen.getByLabelText("Lane capacity (units/day) for S1 to M1");
    await user.clear(cap);
    await user.type(cap, "0");
    expect(screen.getByText("Lane capacity must be at least 1")).toBeInTheDocument();
    expect(cap).toHaveAttribute("aria-invalid", "true");
    await user.clear(cap);
    await user.type(cap, "50");
    expect(screen.queryByText("Lane capacity must be at least 1")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove connection S1 to M1" }));
    expect(screen.getByText(/No connections yet/)).toBeInTheDocument();
  });

  it("needs two nodes before connecting", async () => {
    const { user } = await open("#/networks/new", empty());
    await screen.findByRole("heading", { name: "New network" });
    await addNode(user, "Supplier");
    expect(screen.getByText(/Add at least two nodes, then connect them here/)).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Add a connection" })).toBeDisabled();
  });
});

describe("designer: editing a saved network", () => {
  it("opens it with its status, edits a field, saves with PUT, and says editing never changes existing runs", async () => {
    const { user, b } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    expect(screen.getByText(/has 5 simulation runs/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();           // nothing changed yet
    await user.click(nodeButton("S1"));
    const cap = screen.getByLabelText(/^Capacity/);
    await user.clear(cap);
    await user.type(cap, "50");
    expect(await screen.findByText("Unsaved changes")).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Save changes" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    expect(await screen.findByText(/^Saved at /)).toBeInTheDocument();
    const [put] = b.callsTo("PUT", /\/api\/networks\/1$/);
    expect(put.body.nodes.find((n: any) => n.key === "S1").capacity).toBe(50);
    expect(b.networks[0].nodes.find((n: any) => n.key === "S1")!.capacity).toBe(50);
    expect(b.runs).toHaveLength(5);                                                         // history untouched
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  });

  it("renames a node key everywhere and refuses a taken key", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(nodeButton("M1"));
    const key = screen.getByLabelText(/^Key \(used in/);
    await user.clear(key);
    await user.type(key, "W1");
    expect(screen.getByText("another node already uses the key W1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Rename key/ })).not.toBeInTheDocument();
    await user.clear(key);
    await user.type(key, "FACTORY");
    await user.click(screen.getByRole("button", { name: "Rename key to FACTORY" }));
    expect(screen.getByRole("button", { name: "S1 → FACTORY" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "FACTORY → W1" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /M1/ })).not.toBeInTheDocument();
  });

  it("deleting a node names the connections that go with it, and cancelling changes nothing", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(nodeButton("M1"));
    await user.click(screen.getByRole("button", { name: "Delete M1" }));
    const dlg = within(screen.getByRole("alertdialog"));
    expect(dlg.getByText("S1 → M1")).toBeInTheDocument();
    expect(dlg.getByText("M1 → W1")).toBeInTheDocument();
    await user.click(dlg.getByRole("button", { name: "Cancel" }));
    expect(nodeButton("M1")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Delete M1" }));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: /Delete M1 and 3 connections/ }));
    expect(document.querySelector(".nodelist")!.textContent).not.toMatch(/M1 /);
  });

  it("a duplicate is a new network named 'Copy of …' and is only offered for a saved state", async () => {
    const { user, b } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(nodeButton("S1"));
    const cap = screen.getByLabelText(/^Capacity/);
    await user.clear(cap);
    await user.type(cap, "51");
    expect(screen.getByRole("button", { name: "Duplicate" })).toBeDisabled();
    await user.clear(cap);
    await user.type(cap, String(fx.network.nodes.find((n) => n.key === "S1")!.capacity));
    await waitFor(() => expect(screen.getByRole("button", { name: "Duplicate" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Duplicate" }));
    await waitFor(() => expect(b.networks).toHaveLength(2));
    expect(b.networks[0].name).toBe(`Copy of ${fx.network.name}`);
  });

  it("asks before leaving with unsaved changes; staying keeps them, discarding leaves", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(nodeButton("S1"));
    await user.clear(screen.getByLabelText(/^Capacity/));
    await user.type(screen.getByLabelText(/^Capacity/), "77");
    await user.click(screen.getByRole("link", { name: "Archived" }));
    expect(screen.getByRole("alertdialog", { name: "Leave without saving?" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Stay and keep editing/ }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByLabelText(/^Capacity/)).toHaveValue(77);
    expect(window.location.hash).toBe("#/networks/1");
    await user.click(screen.getByRole("link", { name: "Archived" }));
    await user.click(screen.getByRole("button", { name: /Discard changes and leave/ }));
    expect(await screen.findByRole("heading", { name: "Archived networks" })).toBeInTheDocument();
  });

  it("does not ask when nothing changed", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(screen.getByRole("link", { name: "Archived" }));
    expect(await screen.findByRole("heading", { name: "Archived networks" })).toBeInTheDocument();
  });

  it("reports a missing network and a failing server with a way out", async () => {
    await open("#/networks/99", history());
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the network: Network 99 not found");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to networks" })).toBeInTheDocument();
  });

  it("offers Retry when loading fails and recovers", async () => {
    const b = history();
    let fail = true;
    b.on("GET", /\/api\/networks\/1$/, (c) => (fail ? { status: 500, text: "down" } : b.route(c)));
    const { user } = await open("#/networks/1", b);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load the network/);
    fail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: "Edit network" })).toBeInTheDocument();
  });
});

describe("deleting and archiving", () => {
  it("a network with runs: the dialog explains archiving, and confirming archives it", async () => {
    const { user, b } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(screen.getByRole("button", { name: "Delete network…" }));
    const dlg = within(await screen.findByRole("alertdialog", { name: /^Archive “/ }));
    expect(await dlg.findByText(/archived instead of deleted/)).toBeInTheDocument();
    expect(dlg.getByText(/5 simulation runs/)).toBeInTheDocument();
    expect(dlg.getByText(/no permanent delete/)).toBeInTheDocument();
    await user.click(dlg.getByRole("button", { name: "Archive network" }));
    expect(await screen.findByText(/It is read-only: it cannot be edited or simulated/)).toBeInTheDocument();
    expect(screen.getByText(/so it was archived instead of deleted/)).toBeInTheDocument();
    expect(b.callsTo("DELETE", /\/api\/networks\/1$/)).toHaveLength(1);
    expect(b.networks[0].archived).toBe(true);
    expect(b.runs).toHaveLength(5);
    expect(b.scenarios).toHaveLength(5);
  });

  it("the dialog re-checks the history, so a run made elsewhere still leads to archiving", async () => {
    const b = history();
    let first = true;
    b.on("GET", /\/api\/networks\/1$/, (c) => {                                             // the page loads with stale counts
      if (!first) return b.route(c);
      first = false;
      return { json: { ...fx.network, run_count: 0, scenario_count: 0 } };
    });
    const { user } = await open("#/networks/1", b);
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(screen.getByRole("button", { name: "Delete network…" }));
    expect(await screen.findByRole("alertdialog", { name: /^Archive “/ })).toBeInTheDocument();
  });

  it("a network without runs: the dialog says permanently deleted, cancel keeps it, confirm removes it", async () => {
    const b = empty();
    b.networks = [{ ...structuredClone(fx.network), run_count: 0, scenario_count: 0 }];
    const { user } = await open("#/networks/1", b);
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(screen.getByRole("button", { name: "Delete network…" }));
    const dlg = within(await screen.findByRole("alertdialog", { name: /^Delete “/ }));
    expect(await dlg.findByText(/permanently deleted/)).toBeInTheDocument();
    await user.click(dlg.getByRole("button", { name: "Cancel" }));
    expect(b.networks).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Delete network…" }));
    await user.click(await within(await screen.findByRole("alertdialog")).findByRole("button", { name: "Delete network" }));
    expect(await screen.findByText(/was deleted\./)).toBeInTheDocument();
    expect(b.networks).toHaveLength(0);
    expect(await screen.findByText("No networks yet")).toBeInTheDocument();
  });

  it("Escape closes the dialog without deleting anything; focus starts on the safe button", async () => {
    const { user, b } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(screen.getByRole("button", { name: "Delete network…" }));
    const dlg = await screen.findByRole("alertdialog");
    expect(within(dlg).getByRole("button", { name: "Cancel" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(b.callsTo("DELETE", /networks/)).toHaveLength(0);
  });

  it("a failing delete shows the error and keeps the network", async () => {
    const b = history();
    b.on("DELETE", /\/api\/networks\/1$/, { status: 500, text: "nope" });
    const { user } = await open("#/networks/1", b);
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(screen.getByRole("button", { name: "Delete network…" }));
    await user.click(await within(await screen.findByRole("alertdialog")).findByRole("button", { name: "Archive network" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(b.networks[0].archived).toBe(false);
  });
});

describe("archived networks", () => {
  const archivedBackend = () => {
    const b = history();
    b.networks[0].archived = true; b.networks[0].archived_at = "2026-01-03T00:00:00";
    return b;
  };

  it("are hidden from the Networks list, which links to them", async () => {
    await open("#/networks", archivedBackend());
    expect(await screen.findByText("No networks yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "view archived networks" })).toBeInTheDocument();
  });

  it("are listed on the Archived page with their history size", async () => {
    await open("#/networks/archived", archivedBackend());
    const row = within((await screen.findByRole("link", { name: fx.network.name })).closest("tr")!);
    expect(row.getAllByRole("cell")[1]).toHaveTextContent("5");                                // runs
    expect(row.getAllByRole("cell")[2]).toHaveTextContent("5");                                // scenarios
    expect(row.getByRole("link", { name: /Open history of/ })).toBeInTheDocument();
  });

  it("open read-only: no editing controls, no simulate, and the history is listed", async () => {
    await open("#/networks/1", archivedBackend());
    expect(await screen.findByText("Archived", { selector: ".badge" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Network name")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save|Delete|Add Supplier|Add connection/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open in Simulate" })).not.toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Runs" })).toBeInTheDocument();
    for (const id of [1, 2, 3, 4, 5]) expect(screen.getByRole("checkbox", { name: `Select run ${id}` })).toBeInTheDocument();
  });

  it("can compare archived runs, using the backend's snapshot-based comparison", async () => {
    const { user, b } = await open("#/networks/1", archivedBackend());
    await user.click(await screen.findByRole("checkbox", { name: "Select run 2" }));
    await user.click(screen.getByRole("checkbox", { name: "Select run 1" }));
    await user.click(screen.getByRole("button", { name: /Compare selected \(2\)/ }));
    expect(await screen.findByRole("heading", { name: /Scenario comparison/ })).toBeInTheDocument();
    expect(b.callsTo("POST", /\/compare$/)[0].body.run_ids).toEqual([2, 1]);
  });

  it("opens a run page that draws the network from the run's snapshot, not from the current network", async () => {
    const b = archivedBackend();
    b.networks[0].nodes = [{ key: "ZZ", name: "Tampered", type: "supplier" }];                // the live network no longer resembles the run
    b.networks[0].lanes = [];
    const { user } = await open("#/networks/1", b);
    await user.click((await screen.findAllByRole("button", { name: "View" }))[0]);
    expect(await screen.findByRole("heading", { name: /^Run #\d+ —/ })).toBeInTheDocument();
    const graph = screen.getByRole("group", { name: "Supply chain network" });
    expect(within(graph).getByRole("button", { name: /^S1 / })).toBeInTheDocument();       // from the snapshot
    expect(within(graph).queryByRole("button", { name: /^ZZ/ })).not.toBeInTheDocument();
    expect(screen.getByText(/as it was when this run executed/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^← / })).toBeInTheDocument();
  });

  it("a run page for a run without a stored snapshot says so instead of guessing", async () => {
    const b = history();
    b.on("GET", /\/api\/runs\/1$/, () => ({ json: { ...fx.runs.outage, network: null } }));
    await open("#/runs/1", b);
    expect(await screen.findByText(/has no stored network snapshot/)).toBeInTheDocument();
  });
});

describe("simulation page and snapshots", () => {
  it("history and run views use each run's own snapshot even when the live network was edited", async () => {
    const b = history();
    b.networks[0].nodes = b.networks[0].nodes.map((n) => ({ ...n, name: `Renamed ${n.key}` }));
    const { user } = await open("#/simulate/1", b);
    await user.click((await screen.findAllByRole("button", { name: "View" }))[0]);
    await screen.findByRole("heading", { name: /^Run #\d+ —/ });
    expect(screen.getByText(/Later edits to the network do not change this run/)).toBeInTheDocument();
    const run = within(screen.getByRole("heading", { name: /^Run #\d+ —/ }).closest("section")!);
    expect(run.queryByText(/Renamed S1/)).not.toBeInTheDocument();                           // (the network card above shows the CURRENT network)
    expect(run.getByRole("group", { name: "Supply chain network" })).toBeInTheDocument();
    expect(b.callsTo("GET", /\/api\/scenarios$/)).toHaveLength(0);                          // no dependence on live scenario rows
  });

  it("opening Simulate for a draft network explains why it cannot run and links to the designer", async () => {
    const b = history();
    b.networks[0].ready = false;
    b.networks[0].issues = fx.networkDraft.issues;
    await open("#/simulate/1", b);
    expect(await screen.findByText(/not ready to simulate/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /run simulation/i })).toBeDisabled();
    expect(screen.getByRole("link", { name: "Fix it in the designer" })).toHaveAttribute("href", "#/networks/1");
  });

  it("preselects the network named in the address", async () => {
    const b = history();
    b.networks.push({ ...structuredClone(fx.network), id: 2, name: "Second", run_count: 0 });
    await open("#/simulate/2", b);
    expect(await screen.findByRole("combobox", { name: "Select network" })).toHaveValue("2");
  });
});

describe("networks list and navigation", () => {
  it("shows status, counts and actions; Simulate is offered only for ready networks", async () => {
    const b = history();
    b.networks.push({ ...structuredClone(fx.networkDraft), id: 7, name: "A draft" });
    await open("#/networks", b);
    const ready = within((await screen.findByRole("link", { name: fx.network.name })).closest("tr")!);
    expect(ready.getByText("Ready to simulate")).toBeInTheDocument();
    expect(ready.getByRole("link", { name: `Simulate ${fx.network.name}` })).toBeInTheDocument();
    const draft = within(screen.getByRole("link", { name: "A draft" }).closest("tr")!);
    expect(draft.getByText(/^Draft ·/)).toBeInTheDocument();
    expect(draft.queryByRole("link", { name: /Simulate/ })).not.toBeInTheDocument();
  });

  it("the empty state offers a way to start, including the sample network", async () => {
    const { user, b } = await open("#/networks", empty());
    expect(await screen.findByText("No networks yet")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Start from the sample network" }));
    expect(await screen.findByRole("heading", { name: "Edit network" })).toBeInTheDocument();
    expect(b.networks).toHaveLength(1);
  });

  it("marks the current page in the navigation and shows a not-found page for unknown addresses", async () => {
    await open("#/nope", empty());
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
    expect(within(screen.getByRole("navigation", { name: "Main" })).queryByRole("link", { current: "page" })).toBeNull();
  });

  it("the current section is flagged with aria-current", async () => {
    await open("#/networks/archived", empty());
    await screen.findByRole("heading", { name: "Archived networks" });
    expect(within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { current: "page" })).toHaveTextContent("Archived");
  });
});

describe("robustness", () => {
  it("ignores the result of a superseded validation request", async () => {
    const b = empty();
    const slow = (await import("./test/fakeBackend")).gate<void>();
    let n = 0;
    b.on("POST", /\/networks\/validate$/, async () => {
      n += 1;
      if (n === 1) { await slow.promise; return { json: brokenValidation() }; }                  // the first (old) answer arrives LAST
      return { json: structuredClone(fx.validateOk) };
    });
    const { user } = await open("#/networks/new", b);
    await screen.findByRole("heading", { name: "New network" });
    await addNode(user, "Supplier");
    await waitFor(() => expect(n).toBe(1));
    await addNode(user, "Manufacturer");                                                          // newer edit -> newer request
    await waitFor(() => expect(n).toBe(2));
    expect(await screen.findByText("Ready to simulate", { selector: ".status-line" })).toBeInTheDocument();
    slow.resolve();
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByText("Ready to simulate", { selector: ".status-line" })).toBeInTheDocument();   // the stale error did not win
    expect(screen.queryByText(/Cannot be saved yet/)).not.toBeInTheDocument();
  });

  it("the browser's back/forward cannot silently discard unsaved work", async () => {
    const { user } = await open("#/networks/1", history());
    await screen.findByRole("heading", { name: "Edit network" });
    await user.click(nodeButton("S1"));
    await user.clear(screen.getByLabelText(/^Capacity/));
    await user.type(screen.getByLabelText(/^Capacity/), "88");
    window.location.hash = "#/networks";                                                         // what the back button does
    expect(await screen.findByRole("alertdialog", { name: "Leave without saving?" })).toBeInTheDocument();
    await waitFor(() => expect(window.location.hash).toBe("#/networks/1"));                      // the old address was restored
    expect(screen.getByLabelText(/^Capacity/)).toHaveValue(88);
    await user.click(screen.getByRole("button", { name: /Discard changes and leave/ }));
    expect(await screen.findByRole("heading", { name: "Networks", level: 2 })).toBeInTheDocument();
  });

  it("history rows come from each run's snapshot; the live scenario row is only a fallback for a run without one", async () => {
    const b = history();
    b.scenarios.find((s) => s.id === 2)!.name = "LIVE ROW NAME (must not be used)";
    b.on("GET", /\/api\/runs$/, (c) => {
      const r = b.route(c) as { json: any[] };
      return { json: r.json.map((x) => (x.id === 1 ? { ...x, scenario: null } : x)) };           // run 1 has no snapshot scenario
    });
    await open("#/simulate/1", b);
    const row = (id: number) => screen.getByRole("checkbox", { name: `Select run ${id}` }).closest("tr")!;
    await screen.findByRole("heading", { name: "Runs" });
    expect(row(1)).toHaveTextContent(fx.scenarios.find((s) => s.id === 1)!.name);               // fallback used
    expect(row(2)).not.toHaveTextContent("LIVE ROW NAME");                                       // snapshot preferred
    expect(row(2)).toHaveTextContent(fx.runs.baseline.scenario!.name);
  });
});
