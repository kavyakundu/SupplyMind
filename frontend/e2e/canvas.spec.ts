import { expect, test, type Page } from "@playwright/test";
import { createRequire } from "node:module";
import { API, noHorizontalOverflow } from "./helpers";
import { canvas, centre, dragConnect, dragNode, dropNode, idFromUrl, openCanvas, positionFields, rfEdge, rfNode, sampleViaApi, saveButton, type Net } from "./canvasHelpers";

const axePath = createRequire(import.meta.url).resolve("axe-core");

async function buildThreeOnCanvas(page: Page, name: string) {
  await openCanvas(page);
  await page.getByLabel("Network name").fill(name);
  await dropNode(page, "Supplier", 100, 100);
  await dropNode(page, "Manufacturer", 340, 200);
  await dropNode(page, "Retailer", 580, 120);
  await expect(page.locator(".react-flow__node")).toHaveCount(3);
  await dragConnect(page, "S1", "M1");
  await dragConnect(page, "M1", "R1");
  await expect(page.locator(".react-flow__edge")).toHaveCount(2);
}

test.describe("Canvas: the complete workflow", () => {
  test("build visually, edit, see identical data in the forms, save, reload with the exact layout, validate and simulate", async ({ page, request }) => {
    await openCanvas(page);
    await expect(page.getByText("An empty canvas")).toBeVisible();                      // empty-state instructions
    await expect(saveButton(page)).toBeDisabled();

    await page.getByLabel("Network name").fill("E2E canvas");
    await dropNode(page, "Supplier", 100, 100);
    await dropNode(page, "Manufacturer", 340, 200);
    await dropNode(page, "Retailer", 580, 120);
    await expect(page.getByText("An empty canvas")).toHaveCount(0);
    await expect(rfNode(page, "S1")).toContainText("Supplier");
    await expect(rfNode(page, "S1")).toContainText("95% on time");                      // facts that apply to a supplier
    await expect(rfNode(page, "R1")).toContainText("demand 18/day");                    // ... and to a retailer
    await expect(rfNode(page, "S1")).not.toContainText("demand");

    // connect visually; the lane gets an arrowhead and a label
    await dragConnect(page, "S1", "M1");
    await dragConnect(page, "M1", "R1");
    await expect(rfEdge(page, "S1>M1")).toBeVisible();
    await expect(rfEdge(page, "M1>R1")).toBeVisible();
    await expect(page.locator(".react-flow__edge path[marker-end]").first()).toBeAttached();
    await expect(page.locator(".lane-label").first()).toContainText("2d · 0.5");

    // select the edge and configure it in the side panel
    await page.locator(".lane-label").first().click();
    const side = page.getByRole("complementary", { name: "Details of the selection" });
    await expect(side.getByRole("heading", { name: "S1 → M1" })).toBeVisible();
    await side.getByLabel(/^Lead time/).fill("5");
    await expect(page.locator(".lane-label").first()).toContainText("5d");

    // move a node and edit it in the side panel
    await dragNode(page, "M1", 40, 60);
    await rfNode(page, "M1").locator(".sn-name").click();
    await expect(side.getByRole("heading", { name: "M1 · Manufacturer" })).toBeVisible();
    const moved = await positionFields(page);
    await side.getByLabel("Name", { exact: true }).fill("Central plant");
    await expect(rfNode(page, "M1")).toContainText("Central plant");                     // form change -> canvas
    await side.getByLabel(/^Capacity/).fill("321");
    await expect(rfNode(page, "M1")).toContainText("capacity 321/day");

    // the forms show exactly the same network
    await page.getByRole("tab", { name: "Forms" }).click();
    await expect(page.locator(".nodelist").getByRole("button", { name: /^M1 Central plant/ })).toBeVisible();
    await expect(page.getByLabel("Lead time (days) for S1 to M1")).toHaveValue("5");
    await page.locator(".nodelist").getByRole("button", { name: /^M1 / }).click();
    await expect(page.getByLabel(/^Capacity/)).toHaveValue("321");
    expect(await positionFields(page)).toEqual(moved);

    // a form change shows on the canvas: add a connection in the forms, rename in the forms
    await page.getByLabel("Key (used in lanes, events and traces)").fill("PLANT");
    await page.getByRole("button", { name: "Rename key to PLANT" }).click();
    await page.getByRole("tab", { name: "Canvas" }).click();
    await expect(rfNode(page, "PLANT")).toBeVisible();
    await expect(rfEdge(page, "S1>PLANT")).toBeVisible();

    // save (from the canvas view); positions are persisted
    await expect(page.getByText("Not saved yet")).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: "Ready to simulate" }).first()).toBeVisible();
    await saveButton(page).click();
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    const id = idFromUrl(page);
    const saved: Net = await (await request.get(`${API}/networks/${id}`)).json();
    const plant = saved.nodes.find((n) => n.key === "PLANT")!;
    expect({ x: plant.x, y: plant.y }).toEqual(moved);
    expect(saved.nodes.every((n) => Number.isInteger(n.x) && Number.isInteger(n.y))).toBe(true);
    expect(saved.lanes.map((l) => `${l.source}>${l.target}`)).toEqual(["S1>PLANT", "PLANT>R1"]);
    expect(saved.lanes[0].lead_time).toBe(5);
    expect(saved.ready).toBe(true);

    // reload: the exact layout comes back (compare what the form reports for each node with what was saved)
    await page.goto(`/#/networks/${id}?view=canvas`);
    await page.reload();
    await expect(rfNode(page, "PLANT")).toContainText("Central plant");
    for (const n of saved.nodes) {
      await rfNode(page, n.key).locator(".sn-name").click();
      expect(await positionFields(page)).toEqual({ x: n.x, y: n.y });
    }
    await expect(page.getByText("Unsaved changes")).toHaveCount(0);                      // reopening is not a change

    // run it through the normal workflow
    await page.getByRole("link", { name: "Open in Simulate" }).click();
    await expect(page.getByRole("heading", { name: "Scenario builder" })).toBeVisible();
    await page.getByLabel("Horizon (days)").fill("30");
    await page.getByRole("button", { name: /run simulation/i }).click();
    const heading = page.getByRole("heading", { name: /^Run #\d+ —/ });
    await expect(heading).toBeVisible();
    const runId = Number(/^Run #(\d+)/.exec(await heading.innerText())![1]);
    const run = await (await request.get(`${API}/runs/${runId}`)).json();
    expect(run.network.nodes.map((n: any) => n.key).sort()).toEqual(["PLANT", "R1", "S1"]);
    expect(run.network.nodes.every((n: any) => !("x" in n) && !("y" in n))).toBe(true);   // layout is not part of the snapshot
    expect(run.metrics.total_demand).toBeGreaterThan(0);
  });
});

test.describe("Canvas: connections", () => {
  test("invalid connections are refused with the reason: backwards, duplicate, self", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await page.goto(`/#/networks/${net.id}?view=canvas`);
    await expect(rfNode(page, "M1")).toBeVisible();
    const before = await page.locator(".react-flow__edge").count();

    await dragConnect(page, "W1", "M1");                                                // upstream
    await expect(page.getByRole("status").filter({ hasText: /Cannot connect W1 → M1/ })).toContainText("lanes flow downstream");
    await dragConnect(page, "S1", "M1");                                                // duplicate
    await expect(page.getByRole("status").filter({ hasText: /Cannot connect S1 → M1/ })).toContainText("S1 already supplies M1");
    await dragConnect(page, "M1", "M1");                                                // itself
    await expect(page.getByRole("status").filter({ hasText: /Cannot connect M1 → M1/ })).toContainText("a node cannot supply itself");
    expect(await page.locator(".react-flow__edge").count()).toBe(before);
    await expect(page.getByText("Unsaved changes")).toHaveCount(0);                      // nothing changed
  });

  test("suppliers cannot receive and retailers cannot send: there is no handle to drag", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await page.goto(`/#/networks/${net.id}?view=canvas`);
    await expect(rfNode(page, "S1")).toBeVisible();
    await expect(rfNode(page, "S1").locator(".react-flow__handle.target")).toHaveCount(0);
    await expect(rfNode(page, "R1").locator(".react-flow__handle.source")).toHaveCount(0);
  });

  test("deleting an edge and a node from the canvas; deleting a node asks first", async ({ page }) => {
    await buildThreeOnCanvas(page, "E2E canvas delete");
    // edge: select + Delete
    await page.locator(".lane-label").first().click();
    await page.keyboard.press("Delete");
    await expect(rfEdge(page, "S1>M1")).toHaveCount(0);
    await expect(rfEdge(page, "M1>R1")).toBeVisible();
    // node with a connection: confirm first
    await rfNode(page, "M1").locator(".sn-name").click();
    await page.keyboard.press("Delete");
    const dlg = page.getByRole("alertdialog");
    await expect(dlg).toContainText("M1 → R1");
    await dlg.getByRole("button", { name: "Cancel" }).click();
    await expect(rfNode(page, "M1")).toBeVisible();
    await rfNode(page, "M1").locator(".sn-name").click();
    await page.keyboard.press("Delete");
    await page.getByRole("alertdialog").getByRole("button", { name: /Delete M1 and 1 connection/ }).click();
    await expect(rfNode(page, "M1")).toHaveCount(0);
    await expect(page.locator(".react-flow__edge")).toHaveCount(0);
    // an unconnected node needs no confirmation
    await rfNode(page, "S1").locator(".sn-name").click();
    await page.keyboard.press("Delete");
    await expect(rfNode(page, "S1")).toHaveCount(0);
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
  });
});

test.describe("Canvas: layout and persistence", () => {
  test("moving a node marks the network changed, guards leaving, and persists without changing the topology hash", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    const sc = await (await request.post(`${API}/scenarios`, { data: { network_id: net.id, name: "before", horizon: 20, seed: 2 } })).json();
    const r1 = await (await request.post(`${API}/scenarios/${sc.id}/run`)).json();

    await page.goto(`/#/networks/${net.id}?view=canvas`);
    await expect(rfNode(page, "W1")).toBeVisible();
    await expect(page.getByText("Unsaved changes")).toHaveCount(0);
    await dragNode(page, "W1", 30, 50);
    await expect(page.getByText("Unsaved changes")).toBeVisible();
    await expect(saveButton(page)).toBeEnabled();

    await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Archived" }).click();      // the guard
    const dlg = page.getByRole("alertdialog", { name: "Leave without saving?" });
    await expect(dlg).toBeVisible();
    await dlg.getByRole("button", { name: /Stay and keep editing/ }).click();

    await saveButton(page).click();
    await expect(page.getByText(/^Saved at /)).toBeVisible();
    const after: Net = await (await request.get(`${API}/networks/${net.id}`)).json();
    const w1Before = net.nodes.find((n) => n.key === "W1");
    const w1After = after.nodes.find((n) => n.key === "W1");
    expect([w1After.x, w1After.y]).not.toEqual([w1Before.x, w1Before.y]);

    const sc2 = await (await request.post(`${API}/scenarios`, { data: { network_id: net.id, name: "after", horizon: 20, seed: 2 } })).json();
    const r2 = await (await request.post(`${API}/scenarios/${sc2.id}/run`)).json();
    expect(r2.network_hash).toBe(r1.network_hash);                                       // layout never changes the topology hash
    const cmp = await request.post(`${API}/compare`, { data: { run_ids: [r1.id, r2.id] } });
    expect(cmp.status()).toBe(200);                                                      // ... so these runs stay comparable
  });

  test("a network saved by the forms (positions assigned automatically) opens on the canvas without being marked changed", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await page.goto(`/#/networks/${net.id}?view=canvas`);
    await expect(page.locator(".react-flow__node")).toHaveCount(10);
    await expect(page.locator(".react-flow__edge")).toHaveCount(9);
    await expect(page.getByText("Unsaved changes")).toHaveCount(0);
    await dragNode(page, "S1", 60, 40);
    await expect(page.getByText("Unsaved changes")).toBeVisible();
    await page.getByRole("button", { name: "Auto-arrange" }).click();                    // back to the tier columns = back to the saved layout
    await expect(page.getByText("Unsaved changes")).toHaveCount(0);                      // "changed" means different from what is saved
  });

  test("zoom, pan and fit-to-view work", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await page.goto(`/#/networks/${net.id}?view=canvas`);
    await expect(rfNode(page, "S1")).toBeVisible();
    const scale = async () => Number(/scale\(([\d.]+)\)/.exec((await page.locator(".react-flow__viewport").getAttribute("style")) ?? "")?.[1]);
    const fit = await scale();
    await page.getByRole("button", { name: "zoom in" }).click();
    await expect.poll(scale).toBeGreaterThan(fit);
    await page.getByRole("button", { name: "Fit to view" }).click();
    await expect.poll(async () => Math.abs((await scale()) - fit) < 0.05).toBe(true);
    const tx = async () => (await page.locator(".react-flow__viewport").getAttribute("style")) ?? "";
    const before = await tx();
    const box = (await canvas(page).boundingBox())!;
    await page.mouse.move(box.x + box.width - 30, box.y + box.height - 30);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width - 90, box.y + box.height - 80, { steps: 6 });
    await page.mouse.up();
    expect(await tx()).not.toBe(before);                                                 // panned
    await expect(page.getByText("Unsaved changes")).toHaveCount(0);                      // the viewport is not part of the network
  });
});

test.describe("Canvas: keyboard, accessibility and small screens", () => {
  test("a node can be selected and moved with the keyboard alone, and positioned numerically", async ({ page }) => {
    await buildThreeOnCanvas(page, "E2E canvas keyboard");
    await page.getByRole("button", { name: "Add Supplier", exact: true }).focus();
    await rfNode(page, "S1").focus();
    await expect(rfNode(page, "S1")).toBeFocused();
    await page.keyboard.press("Enter");
    const side = page.getByRole("complementary", { name: "Details of the selection" });
    await expect(side.getByRole("heading", { name: "S1 · Supplier" })).toBeVisible();
    const before = await positionFields(page);
    await rfNode(page, "S1").focus();
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowRight");
    await expect.poll(async () => (await positionFields(page)).x).toBeGreaterThan(before.x);
    await side.getByLabel(/^Canvas position X/).fill("123");                            // numeric alternative to dragging
    await expect(side.getByLabel(/^Canvas position X/)).toHaveValue("123");
    expect(await rfNode(page, "S1").evaluate((e) => (e as HTMLElement).style.transform)).toContain("123px");
    // the node has a meaningful accessible name
    await expect(rfNode(page, "S1")).toHaveAccessibleName(/^S1, Supplier 1, Supplier\./);
    await expect(rfEdge(page, "S1>M1")).toHaveAttribute("aria-label", /S1 supplies M1, lead time 2 days/);
  });

  test("everything the canvas does can also be done without it (forms view)", async ({ page }) => {
    await page.goto("/#/networks/new");
    await page.getByRole("button", { name: "Add Supplier", exact: true }).click();
    await page.getByRole("button", { name: "Add Retailer", exact: true }).click();
    await page.getByLabel("From (supplies)").selectOption({ value: "S1" });
    await page.getByLabel("To (receives)").selectOption({ value: "R1" });
    await page.getByRole("button", { name: "Add connection" }).click();
    await page.getByRole("tab", { name: "Canvas" }).click();
    await expect(rfEdge(page, "S1>R1")).toBeAttached();
  });

  test("the canvas view has no accessibility violations (desktop, with a selection and with the dialog open)", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await page.goto(`/#/networks/${net.id}?view=canvas`);
    await expect(rfNode(page, "S1")).toBeVisible();
    const axe = async () => {
      await page.addScriptTag({ path: axePath });
      return page.evaluate(async () => {
        // @ts-expect-error injected
        const r = await window.axe.run(document.body);
        return r.violations.map((v: any) => `${v.id} (${v.impact}): ${v.help} :: ${v.nodes.slice(0, 2).map((n: any) => n.html.slice(0, 100)).join(" | ")}`);
      });
    };
    expect(await axe()).toEqual([]);
    await rfNode(page, "M1").locator(".sn-name").click();
    expect(await axe()).toEqual([]);
    await page.locator(".lane-label").first().click();
    expect(await axe()).toEqual([]);
    await rfNode(page, "M1").locator(".sn-name").click();
    await page.keyboard.press("Delete");
    await expect(page.getByRole("alertdialog")).toBeVisible();
    expect(await axe()).toEqual([]);
  });

  for (const [width, height] of [[820, 1000], [375, 800], [320, 700]] as const) {
    test(`at ${width}px the canvas has no horizontal overflow and details open in a drawer when needed`, async ({ page, request }) => {
      const net = await sampleViaApi(request);
      await page.setViewportSize({ width, height });
      await page.goto(`/#/networks/${net.id}?view=canvas`);
      await expect(rfNode(page, "S1")).toBeVisible();
      expect(await noHorizontalOverflow(page)).toBe(true);
      const side = page.getByRole("complementary", { name: "Details of the selection" });
      await expect(side).toBeHidden();                                                    // drawer is closed until something is selected
      await page.getByRole("button", { name: "Add Supplier", exact: true }).click();     // add -> selected -> drawer opens
      await expect(side).toBeVisible();
      await expect(side.getByLabel("Name", { exact: true })).toBeVisible();
      expect(await noHorizontalOverflow(page)).toBe(true);
      const box = (await side.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width + 0.5);
      await side.getByRole("button", { name: "Close details" }).click();
      await expect(side).toBeHidden();
    });
  }
});
