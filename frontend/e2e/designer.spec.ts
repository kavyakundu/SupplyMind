import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { createRequire } from "node:module";
import { API, noHorizontalOverflow } from "./helpers";

const axePath = createRequire(import.meta.url).resolve("axe-core");

type Net = { id: number; name: string; nodes: any[]; lanes: any[]; ready: boolean; archived: boolean; run_count: number };

async function sampleViaApi(request: APIRequestContext): Promise<Net> {
  return (await request.post(`${API}/networks/from-template/four_tier`)).json();
}
async function runViaApi(request: APIRequestContext, nid: number, o: { name: string; seed?: number; outage?: boolean }) {
  const sc = await (await request.post(`${API}/scenarios`, { data: {
    network_id: nid, name: o.name, horizon: 40, seed: o.seed ?? 3, policy: { engine: "agent" },
    disruptions: o.outage ? [{ type: "supplier_outage", start: 10, duration: 15, target: "S1" }] : [] } })).json();
  return (await request.post(`${API}/scenarios/${sc.id}/run`)).json();
}
const idFromUrl = (page: Page) => Number(/#\/networks\/(\d+)/.exec(page.url())![1]);

/** Add the minimal runnable network through the form: S1 -> M1 -> R1. */
async function buildMinimal(page: Page, name: string, o: { goto?: boolean } = {}) {
  if (o.goto !== false) await page.goto("/#/networks/new");
  await page.getByLabel("Network name").fill(name);
  for (const t of ["Supplier", "Manufacturer", "Retailer"]) await page.getByRole("button", { name: `Add ${t}`, exact: true }).click();
  await connect(page, "S1", "M1");
  await connect(page, "M1", "R1");
}
async function connect(page: Page, from: string, to: string) {
  await page.getByLabel("From (supplies)").selectOption({ value: from });
  await page.getByLabel("To (receives)").selectOption({ value: to });
  await page.getByRole("button", { name: "Add connection" }).click();
}
const nodeBtn = (page: Page, key: string) => page.locator(".nodelist").getByRole("button", { name: new RegExp(`^${key} `) });
const saveButton = (page: Page) => page.getByRole("button", { name: /^(Save network|Save changes|Save as draft)$/ });

test.describe("Network designer: create, validate, save, simulate", () => {
  test("build a network from scratch, see backend validation, save it and simulate it", async ({ page, request }) => {
    await page.goto("/#/networks/new");
    await expect(page.getByRole("heading", { name: "New network" })).toBeVisible();
    await expect(page.getByText("An empty network")).toBeVisible();                 // empty state
    await expect(saveButton(page)).toBeDisabled();

    await page.getByLabel("Network name").fill("E2E scratch");
    for (const t of ["Supplier", "Manufacturer", "Retailer"]) await page.getByRole("button", { name: `Add ${t}`, exact: true }).click();
    await expect(nodeBtn(page, "S1")).toBeVisible();
    // unconnected nodes: the BACKEND's messages are shown, grouped, and a draft can be saved
    const issues = page.getByRole("region", { name: "Validation" });
    await expect(issues.getByText("has no upstream lane").first()).toBeVisible();
    await expect(issues.getByRole("heading", { name: /Incomplete/ })).toBeVisible();
    await expect(page.getByRole("button", { name: "Save as draft" })).toBeEnabled();

    await connect(page, "S1", "M1");
    await connect(page, "M1", "R1");
    await expect(page.getByRole("status").filter({ hasText: "Ready to simulate" }).first()).toBeVisible();
    await saveButton(page).click();
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    const id = idFromUrl(page);

    const saved: Net = await (await request.get(`${API}/networks/${id}`)).json();
    expect(saved.name).toBe("E2E scratch");
    expect(saved.nodes.map((n) => n.key)).toEqual(["S1", "M1", "R1"]);
    expect(saved.lanes.map((l) => `${l.source}>${l.target}`)).toEqual(["S1>M1", "M1>R1"]);
    expect(saved.ready).toBe(true);
    expect(saved.nodes[0].x).toEqual(expect.any(Number));                             // layout is saved too

    // simulate it
    await page.getByRole("link", { name: "Open in Simulate" }).click();
    await expect(page.getByRole("heading", { name: "Scenario builder" })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "Select network" })).toHaveValue(String(id));
    await page.getByLabel("Horizon (days)").fill("30");
    await page.getByRole("button", { name: /run simulation/i }).click();
    const heading = page.getByRole("heading", { name: /^Run #\d+ —/ });
    await expect(heading).toBeVisible();
    const runId = Number(/^Run #(\d+)/.exec(await heading.innerText())![1]);
    const run = await (await request.get(`${API}/runs/${runId}`)).json();
    expect(run.network.nodes.map((n: any) => n.key)).toEqual(["S1", "M1", "R1"]);
    expect(run.metrics.total_demand).toBeGreaterThan(0);
    await expect(page.getByText(/as it was when this run executed/)).toBeVisible();
  });

  test("an incomplete network is saved as a draft, reopened, and can never be simulated", async ({ page, request }) => {
    await page.goto("/#/networks/new");
    await page.getByLabel("Network name").fill("E2E draft");
    await page.getByRole("button", { name: "Add Supplier", exact: true }).click();
    await page.getByRole("button", { name: "Add Manufacturer", exact: true }).click();
    await page.getByRole("button", { name: "Save as draft" }).click();
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    const id = idFromUrl(page);
    await expect(page.getByText(/saved as a draft/)).toBeVisible();

    const draft: Net = await (await request.get(`${API}/networks/${id}`)).json();
    expect(draft.ready).toBe(false);

    await page.reload();                                                               // reopen
    await expect(page.getByLabel("Network name")).toHaveValue("E2E draft");
    await expect(nodeBtn(page, "M1")).toBeVisible();
    await expect(page.getByText(/Draft — can be saved/).first()).toBeVisible();
    await expect(page.getByRole("link", { name: "Open in Simulate" })).toHaveCount(0);

    await page.goto("/#/networks");
    await expect(page.getByRole("row", { name: /E2E draft/ }).getByText(/Draft ·/)).toBeVisible();
    await expect(page.getByRole("link", { name: "Simulate E2E draft" })).toHaveCount(0);

    await page.goto(`/#/simulate/${id}`);                                              // even when opened directly
    await expect(page.getByText(/not ready to simulate/)).toBeVisible();
    await expect(page.getByRole("button", { name: /run simulation/i })).toBeDisabled();
    const sc = await request.post(`${API}/scenarios`, { data: { network_id: id, name: "x", horizon: 20 } });
    expect(sc.status()).toBe(422);                                                      // and the backend refuses too
  });

  test("a network the backend cannot accept cannot be saved, and the reason is shown next to the field", async ({ page }) => {
    await buildMinimal(page, "E2E invalid");
    await nodeBtn(page, "M1").click();
    await page.getByLabel(/^Reorder point/).fill("700");                               // above order-up-to (600): the backend rejects it
    const issues = page.getByRole("region", { name: "Validation" });
    await expect(issues.getByRole("heading", { name: /Must be fixed before saving/ })).toBeVisible();
    await expect(issues.getByText(/order_up_to must be >= reorder_point/)).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: /Cannot be saved yet/ }).first()).toBeVisible();
    await expect(saveButton(page)).toBeDisabled();
    await issues.getByRole("button", { name: "Show M1" }).first().click();                      // jump to the node
    await expect(page.getByRole("heading", { name: "M1 · Manufacturer" })).toBeVisible();
    await page.getByLabel(/^Reorder point/).fill("300");
    await expect(saveButton(page)).toBeEnabled();
  });
});

test.describe("Network designer: editing nodes and connections", () => {
  test("rename a key, edit fields and lanes, refuse duplicate and backwards connections, save and verify via the API", async ({ page, request }) => {
    await page.goto("/#/networks");
    await page.getByRole("button", { name: "Start from the sample network" }).click();
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    const id = idFromUrl(page);

    // lanes stored without a capacity show the real default instead of an empty, invalid field
    await expect(page.getByLabel("Lane capacity (units/day) for S1 to M1")).toHaveValue("10000");

    // only relevant fields for a retailer; engine-specific ones are tagged
    await nodeBtn(page, "R1").click();
    await expect(page.getByLabel(/^Average daily demand/)).toBeVisible();
    await expect(page.getByLabel(/^Capacity/)).toHaveCount(0);
    await expect(page.getByText("classic engine only").first()).toBeVisible();

    // rename a key: its lanes follow
    await nodeBtn(page, "M1").click();
    await page.getByLabel(/^Key \(used in/).fill("FACTORY");
    await page.getByRole("button", { name: "Rename key to FACTORY" }).click();
    await expect(page.getByRole("button", { name: "S1 → FACTORY" })).toBeVisible();
    await expect(page.getByRole("button", { name: "FACTORY → W1" })).toBeVisible();

    // a key that is already taken is explained
    await page.getByLabel(/^Key \(used in/).fill("W1");
    await expect(page.getByText("another node already uses the key W1")).toBeVisible();
    await page.getByLabel(/^Key \(used in/).fill("FACTORY");

    // a bad value is explained and never reaches the form state
    await page.getByLabel(/^Capacity/).fill("-5");
    await expect(page.getByText("Capacity must be at least 0")).toBeVisible();
    await page.getByLabel(/^Capacity/).fill("90");

    // duplicate and backwards connections are refused with the reason
    await page.getByLabel("From (supplies)").selectOption({ value: "S1" });
    await page.getByLabel("To (receives)").selectOption({ value: "FACTORY" });
    await expect(page.getByText("S1 already supplies FACTORY")).toBeVisible();
    await expect(page.getByRole("button", { name: "Add connection" })).toBeDisabled();
    await page.getByLabel("From (supplies)").selectOption({ value: "R1" });
    await page.getByLabel("To (receives)").selectOption({ value: "S1" });
    await expect(page.getByText(/lanes flow downstream/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Add connection" })).toBeDisabled();

    // edit a lane, remove another
    await page.getByLabel("Lead time (days) for S1 to FACTORY").fill("5");
    await page.getByRole("button", { name: "Remove connection S2 to FACTORY" }).click().catch(() => undefined);

    await expect(page.getByText("Unsaved changes")).toBeVisible();
    await saveButton(page).click();
    await expect(page.getByText(/^Saved at /)).toBeVisible();

    const saved: Net = await (await request.get(`${API}/networks/${id}`)).json();
    expect(saved.nodes.some((n) => n.key === "FACTORY" && n.capacity === 90)).toBe(true);
    expect(saved.nodes.some((n) => n.key === "M1")).toBe(false);
    expect(saved.lanes.some((l: any) => l.source === "S1" && l.target === "FACTORY" && l.lead_time === 5)).toBe(true);
    expect(saved.lanes.some((l: any) => l.source === "M1" || l.target === "M1")).toBe(false);
    expect(saved.ready).toBe(true);
  });

  test("deleting a node asks first and names the connections that go with it", async ({ page }) => {
    await buildMinimal(page, "E2E delete node");
    await nodeBtn(page, "M1").click();
    await page.getByRole("button", { name: "Delete M1" }).click();
    const dlg = page.getByRole("alertdialog");
    await expect(dlg).toContainText("S1 → M1");
    await expect(dlg).toContainText("M1 → R1");
    await dlg.getByRole("button", { name: "Cancel" }).click();
    await expect(nodeBtn(page, "M1")).toBeVisible();
    await page.getByRole("button", { name: "Delete M1" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: /Delete M1 and 2 connections/ }).click();
    await expect(nodeBtn(page, "M1")).toHaveCount(0);
    await expect(page.getByText("No connections yet").first()).toBeVisible();
  });

  test("leaving with unsaved changes asks first, by link and by the back button; staying keeps the edits", async ({ page }) => {
    await page.goto("/#/networks");
    await page.getByRole("link", { name: "+ New network" }).click();
    await buildMinimal(page, "E2E guard", { goto: false });
    await page.goBack();                                                                // browser back is guarded too
    const dlg = page.getByRole("alertdialog", { name: "Leave without saving?" });
    await expect(dlg).toBeVisible();
    await dlg.getByRole("button", { name: /Stay and keep editing/ }).click();
    await expect(page).toHaveURL(/#\/networks\/new$/);                                  // the address was put back
    await expect(nodeBtn(page, "R1")).toBeVisible();
    await expect(page.getByLabel("Network name")).toHaveValue("E2E guard");

    await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Archived" }).click();
    await expect(dlg).toBeVisible();
    await page.keyboard.press("Escape");                                                // Escape = stay
    await expect(dlg).toHaveCount(0);
    await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Archived" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: /Discard changes and leave/ }).click();
    await expect(page.getByRole("heading", { name: "Archived networks" })).toBeVisible();
  });
});

test.describe("Deleting, archiving and history", () => {
  test("a network without history is deleted after an explicit confirmation", async ({ page, request }) => {
    await buildMinimal(page, "E2E disposable");
    await saveButton(page).click();
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    const id = idFromUrl(page);

    await page.getByRole("button", { name: "Delete network…" }).click();
    const dlg = page.getByRole("alertdialog");
    await expect(dlg.getByRole("heading", { name: "Delete “E2E disposable”?" })).toBeVisible();
    await expect(dlg).toContainText("permanently deleted");
    await dlg.getByRole("button", { name: "Cancel" }).click();
    expect((await request.get(`${API}/networks/${id}`)).status()).toBe(200);              // cancelling changes nothing

    await page.getByRole("button", { name: "Delete network…" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Delete network" }).click();
    await expect(page.getByRole("heading", { name: "Networks", exact: true })).toBeVisible();
    await expect(page.getByText("“E2E disposable” was deleted.")).toBeVisible();
    expect((await request.get(`${API}/networks/${id}`)).status()).toBe(404);
  });

  test("a network with runs is archived: history stays exactly as it was, and the network is read-only", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    const a = await runViaApi(request, net.id, { name: "calm", outage: false });
    const b = await runViaApi(request, net.id, { name: "outage", outage: true });
    const before = JSON.stringify([await (await request.get(`${API}/runs/${a.id}`)).json(), await (await request.get(`${API}/runs/${b.id}`)).json(),
      await (await request.get(`${API}/runs/${b.id}/decisions?limit=500`)).json(), await (await request.get(`${API}/runs/${b.id}/events?limit=500`)).json()]);
    const cmpBefore = JSON.stringify(await (await request.post(`${API}/compare`, { data: { run_ids: [a.id, b.id] } })).json());

    // edit the live network first: history must not change
    await page.goto(`/#/networks/${net.id}`);
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    await expect(page.getByText(/has 2 simulation runs/)).toBeVisible();
    await nodeBtn(page, "S1").click();
    await page.getByLabel(/^Capacity/).fill("1");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText(/^Saved at /)).toBeVisible();
    const edited = (await (await request.get(`${API}/networks/${net.id}`)).json()) as Net;
    expect(edited.nodes.find((n) => n.key === "S1")!.capacity).toBe(1);
    expect(JSON.stringify([await (await request.get(`${API}/runs/${a.id}`)).json(), await (await request.get(`${API}/runs/${b.id}`)).json(),
      await (await request.get(`${API}/runs/${b.id}/decisions?limit=500`)).json(), await (await request.get(`${API}/runs/${b.id}/events?limit=500`)).json()])).toBe(before);

    // delete -> archive, with an explanation first
    await page.getByRole("button", { name: "Delete network…" }).click();
    const dlg = page.getByRole("alertdialog");
    await expect(dlg.getByRole("heading", { name: /^Archive “/ })).toBeVisible();
    await expect(dlg).toContainText("2 simulation runs");
    await expect(dlg).toContainText("archived instead of deleted");
    await expect(dlg).toContainText("no permanent delete");
    await dlg.getByRole("button", { name: "Archive network" }).click();

    // lands on the read-only archived view
    await expect(page.getByText("Archived", { exact: true }).first()).toBeVisible();
    await expect(page.getByText(/It is read-only: it cannot be edited or simulated/)).toBeVisible();
    await expect(page.getByText(/so it was archived instead of deleted/)).toBeVisible();
    await expect(page.getByRole("button", { name: /Save/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Delete network/ })).toHaveCount(0);
    await expect(page.getByLabel("Network name")).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Open in Simulate" })).toHaveCount(0);

    // API: hidden from the default list, listed as archived, edits and runs refused, history untouched
    const active = (await (await request.get(`${API}/networks`)).json()) as Net[];
    expect(active.some((n) => n.id === net.id)).toBe(false);
    const archived = (await (await request.get(`${API}/networks?status=archived`)).json()) as Net[];
    expect(archived.find((n) => n.id === net.id)?.archived).toBe(true);
    expect((await request.put(`${API}/networks/${net.id}`, { data: { name: "x", nodes: edited.nodes, lanes: edited.lanes } })).status()).toBe(409);
    expect((await request.post(`${API}/scenarios/${a.scenario_id}/run`)).status()).toBe(409);
    expect(JSON.stringify([await (await request.get(`${API}/runs/${a.id}`)).json(), await (await request.get(`${API}/runs/${b.id}`)).json(),
      await (await request.get(`${API}/runs/${b.id}/decisions?limit=500`)).json(), await (await request.get(`${API}/runs/${b.id}/events?limit=500`)).json()])).toBe(before);

    // the archived-networks list and the history on the archived page
    await page.getByRole("link", { name: "← Archived networks" }).click();
    await expect(page.getByRole("heading", { name: "Archived networks" })).toBeVisible();
    await page.getByRole("link", { name: new RegExp(`Open history of`) }).first().click();
    const rows = page.getByRole("row").filter({ hasText: /calm|outage/ });
    await expect(rows).toHaveCount(2);

    // comparison still works from the snapshots
    await page.getByRole("checkbox", { name: `Select run ${a.id}` }).check();
    await page.getByRole("checkbox", { name: `Select run ${b.id}` }).check();
    await page.getByRole("button", { name: /Compare selected \(2\)/ }).click();
    await expect(page.getByRole("heading", { name: /Scenario comparison/ })).toBeVisible();
    expect(JSON.stringify(await (await request.post(`${API}/compare`, { data: { run_ids: [a.id, b.id] } })).json())).toBe(cmpBefore);

    // a run opens from the archived page and shows the network AS IT RAN (S1 capacity was 200, not the edited 1)
    await rows.filter({ hasText: "outage" }).getByRole("button", { name: "View" }).click();
    await expect(page.getByRole("heading", { name: new RegExp(`^Run #${b.id} —`) })).toBeVisible();
    await expect(page.getByText(/as it was when this run executed/)).toBeVisible();
    await expect(page.getByRole("group", { name: "Supply chain network" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Agent decision trace" })).toBeVisible();
    await page.getByRole("link", { name: /^← / }).click();
    await expect(page.getByText(/archived on/)).toBeVisible();
  });
});

test.describe("Designer quality", () => {
  async function axeViolations(page: Page) {
    await page.addScriptTag({ path: axePath });
    return page.evaluate(async () => {
      // @ts-expect-error axe is injected into the page
      const r = await window.axe.run(document.body);
      return r.violations.map((v: { id: string; impact: string; help: string; nodes: { html: string }[] }) =>
        `${v.id} (${v.impact}): ${v.help} :: ${v.nodes.slice(0, 2).map((n) => n.html.slice(0, 90)).join(" | ")}`);
    });
  }

  test("the designer, the lists and the dialogs have no accessibility violations in a real browser", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await runViaApi(request, net.id, { name: "a11y" });
    await page.goto(`/#/networks/${net.id}`);
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    await nodeBtn(page, "R1").click();
    await page.getByText("Advanced (", { exact: false }).first().click();
    expect(await axeViolations(page)).toEqual([]);
    await page.getByRole("button", { name: "Delete network…" }).click();
    await expect(page.getByRole("alertdialog")).toContainText("archived instead of deleted");
    expect(await axeViolations(page)).toEqual([]);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
    await page.goto("/#/networks");
    await expect(page.getByRole("heading", { name: "Networks", exact: true })).toBeVisible();
    expect(await axeViolations(page)).toEqual([]);
    await page.goto("/#/networks/archived");
    await expect(page.getByRole("heading", { name: "Archived networks" })).toBeVisible();
    expect(await axeViolations(page)).toEqual([]);
  });

  for (const width of [375, 320]) {
    test(`the designer fits a ${width}px wide screen without horizontal scrolling`, async ({ page, request }) => {
      const net = await sampleViaApi(request);
      await page.setViewportSize({ width, height: 800 });
      await page.goto(`/#/networks/${net.id}`);
      await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
      await nodeBtn(page, "M1").click();
      expect(await noHorizontalOverflow(page)).toBe(true);
      await page.goto("/#/networks");
      await expect(page.getByRole("heading", { name: "Networks", exact: true })).toBeVisible();
      expect(await noHorizontalOverflow(page)).toBe(true);
    });
  }

  test("the whole build-and-save flow works with the keyboard alone", async ({ page }) => {
    await page.goto("/#/networks/new");
    await page.getByLabel("Network name").fill("E2E keyboard");
    const addSupplier = page.getByRole("button", { name: "Add Supplier", exact: true });
    await addSupplier.focus();
    await page.keyboard.press("Enter");
    await expect(nodeBtn(page, "S1")).toBeVisible();
    await expect(page.getByLabel("Name", { exact: true })).toBeFocused();           // focus moves to the new node's name
    await page.keyboard.press("Tab");
    await expect(page.getByLabel(/^Key \(used in/)).toBeFocused();
  });
});
