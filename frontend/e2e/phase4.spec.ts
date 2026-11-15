import { expect, test } from "@playwright/test";
import { canvas, dragConnect, dragNode, dropNode, idFromUrl, openCanvas, positionFields, rfEdge, rfNode, sampleViaApi, saveButton, type Net } from "./canvasHelpers";
import { API, addOutage, configure, resultsSection, runSimulation, traceOf } from "./helpers";

/** Run again while a previous run is still on screen: wait until the heading shows a NEW run id before reading it. */
async function runNext(page: import("@playwright/test").Page, previousId: number): Promise<number> {
  await page.getByRole("button", { name: /run simulation/i }).click();
  const heading = page.getByRole("heading", { name: /^Run #\d+ —/ });
  await expect(heading).not.toHaveText(new RegExp(`^Run #${previousId} `));
  return Number(/^Run #(\d+)/.exec(await heading.innerText())![1]);
}
const json = async (r: { json(): Promise<any> }) => r.json();

test.describe("Phase 4: a canvas-built network through both simulation engines", () => {
  test("design on the canvas, save, validate, run the classic engine, run the agent engine, and keep both snapshots", async ({ page, request }) => {
    await page.setViewportSize({ width: 1280, height: 1400 });                              // the whole editor fits: drags never need the page to scroll
    // ---- 1-4. build visually: two suppliers, a manufacturer, a warehouse, two retailers; directed lanes
    await openCanvas(page);
    await page.getByLabel("Network name").fill("E2E both engines");
    const drops: [string, number, number][] = [["Supplier", 110, 90], ["Supplier", 110, 280], ["Manufacturer", 310, 90], ["Warehouse", 510, 90],
      ["Retailer", 510, 280], ["Retailer", 310, 440]];                                      // S1 S2 M1 W1 R1 R2
    for (const [i, [type, x, y]] of drops.entries()) {
      await dropNode(page, type, x, y);
      await expect(page.locator(".react-flow__node")).toHaveCount(i + 1);                    // each drop lands before the next starts
    }
    for (const [from, to] of [["S1", "M1"], ["S2", "M1"], ["M1", "W1"], ["W1", "R1"], ["W1", "R2"]]) {
      await dragConnect(page, from, to);
      await expect(rfEdge(page, `${from}>${to}`)).toBeAttached();
    }
    await expect(page.locator(".react-flow__edge")).toHaveCount(5);

    // ---- 5. configure node and lane properties in the details panel
    const side = page.getByRole("complementary", { name: "Details of the selection" });
    await rfNode(page, "S1").locator(".sn-name").click();
    await side.getByLabel(/^Capacity/).fill("300");
    await side.getByLabel(/^Reliability/).fill("0.9");
    await rfNode(page, "R1").locator(".sn-name").click();
    await side.getByLabel(/^Average daily demand/).fill("20");
    await rfNode(page, "R2").locator(".sn-name").click();
    await side.getByLabel(/^Average daily demand/).fill("12");
    await rfEdge(page, "S1>M1").focus();                                                     // lanes are keyboard-selectable (labels can be crowded)
    await page.keyboard.press("Enter");
    await expect(side.getByRole("heading", { name: "S1 → M1" })).toBeVisible();
    await side.getByLabel(/^Lead time/).fill("3");

    // ---- 6-7. validate (the backend's verdict is shown) and save
    await expect(page.getByRole("status").filter({ hasText: "Ready to simulate" }).first()).toBeVisible();
    await saveButton(page).click();
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    const id = idFromUrl(page);
    const saved: Net = await json(await request.get(`${API}/networks/${id}`));
    expect(saved.ready).toBe(true);
    expect(saved.nodes.map((n) => n.key).sort()).toEqual(["M1", "R1", "R2", "S1", "S2", "W1"]);
    expect(saved.lanes).toHaveLength(5);
    expect(saved.nodes.find((n) => n.key === "S1")).toMatchObject({ capacity: 300, reliability: 0.9 });
    expect(saved.nodes.find((n) => n.key === "R1")!.demand_mean).toBe(20);
    expect(saved.lanes.find((l) => l.source === "S1")!.lead_time).toBe(3);
    const verdict = await json(await request.post(`${API}/networks/validate`, { data: { nodes: saved.nodes, lanes: saved.lanes } }));
    expect(verdict).toMatchObject({ ready: true, can_save: true });
    expect(verdict.issues.filter((i: any) => i.severity === "error")).toEqual([]);

    // ---- 8-9. run the classic (legacy) engine
    await page.getByRole("link", { name: "Open in Simulate" }).click();
    await expect(page.getByRole("heading", { name: "Scenario builder" })).toBeVisible();
    await configure(page, { name: "legacy run", horizon: 40, seed: 11 });
    await addOutage(page, { start: 10, days: 10 });
    await page.getByRole("combobox", { name: "Engine" }).selectOption("legacy");
    const legacyId = await runSimulation(page);
    const legacyUi = resultsSection(page, legacyId);
    await expect(legacyUi.getByRole("heading", { name: "Agent decision trace" })).toHaveCount(0);       // not an agent run
    await expect(legacyUi.locator(".kpi", { hasText: "Detection lag" })).toHaveCount(0);
    const legacy = await json(await request.get(`${API}/runs/${legacyId}`));
    expect(legacy.metrics.engine).toBeUndefined();
    expect(legacy.timeseries).toHaveLength(40);
    expect(legacy.metrics.total_demand).toBeGreaterThan(0);                                               // invariants, not exact numbers
    expect(legacy.metrics.fill_rate).toBeGreaterThanOrEqual(0);
    expect(legacy.metrics.fill_rate).toBeLessThanOrEqual(1);
    expect(legacy.metrics.total_served).toBeLessThanOrEqual(legacy.metrics.total_demand + 1e-6);
    expect(legacy.metrics.total_served + legacy.metrics.lost_sales).toBeCloseTo(legacy.metrics.total_demand, 3);
    expect(legacy.timeseries.every((t: any) => t.fill_rate >= 0 && t.fill_rate <= 1)).toBe(true);
    await expect(legacyUi.locator(".kpi", { hasText: "Fill rate" }).locator(".kv")).toHaveText(`${(legacy.metrics.fill_rate * 100).toFixed(1)}%`);
    expect((await json(await request.get(`${API}/runs/${legacyId}/decisions`))).total).toBe(0);          // the classic engine has no agent trace

    // ---- 10-11. the same network through the independent-agent engine
    await configure(page, { name: "agent run" });
    await page.getByRole("combobox", { name: "Engine" }).selectOption("agent");
    const agentId = await runNext(page, legacyId);
    const agentUi = resultsSection(page, agentId);
    await expect(agentUi.getByRole("heading", { name: "Agent decision trace" })).toBeVisible();
    await expect(agentUi.locator(".kpi", { hasText: "Detection lag" })).toBeVisible();
    const agent = await json(await request.get(`${API}/runs/${agentId}`));
    expect(agent.metrics.engine).toBe("agent");
    expect(agent.timeseries).toHaveLength(40);
    const c = agent.metrics.conservation;
    expect(c.initial_stock + c.supplied).toBe(c.served + c.final_stock + c.in_transit);                   // units are conserved
    expect(Object.keys(agent.metrics.agents).sort()).toEqual(["M1", "R1", "R2", "S1", "S2", "W1"]);      // one agent per designed node
    expect(agent.metrics.bullwhip).toBeTruthy();
    const trace = traceOf(agentUi);
    const agents = await trace.getByRole("combobox", { name: "Trace agent" }).locator("option").allInnerTexts();
    expect(agents.join(" ")).toContain("LOGISTICS");
    for (const k of ["S1", "S2", "M1", "W1", "R1", "R2"]) expect(agents.some((a) => a.includes(k))).toBe(true);
    await trace.getByRole("combobox", { name: "Trace agent" }).selectOption("R1");
    const r1 = await json(await request.get(`${API}/runs/${agentId}/decisions`, { params: { agent: "R1", limit: "2000" } }));
    expect(r1.total).toBeGreaterThan(0);
    await expect(trace.getByText(/^Showing /)).toContainText(`of ${r1.total}`);
    await expect(trace.locator(".dec").first()).toBeVisible();
    // the outage story is told by the agents: S1 goes down on its own day, its buyer finds out afterwards
    const down = (await json(await request.get(`${API}/runs/${agentId}/decisions`, { params: { agent: "S1", kind: "went_down" } }))).items;
    const found = (await json(await request.get(`${API}/runs/${agentId}/decisions`, { params: { agent: "M1", kind: "detected_outage" } }))).items;
    expect(down[0].day).toBe(10);
    expect(found.length).toBeGreaterThan(0);
    expect(found[0].day).toBeGreaterThan(10);

    // ---- both runs keep their own immutable snapshots
    const snapshots = [legacy.network, agent.network];
    for (const s of snapshots) {
      expect(s.network_id).toBe(id);
      expect(s.nodes.map((n: any) => n.key).sort()).toEqual(["M1", "R1", "R2", "S1", "S2", "W1"]);
      expect(s.lanes).toHaveLength(5);
      expect(s.nodes.every((n: any) => !("x" in n) && !("y" in n))).toBe(true);                         // layout is not simulation data
      expect(s.nodes.find((n: any) => n.key === "S1")).toMatchObject({ capacity: 300, reliability: 0.9 });
      expect(s.reconstructed).toBe(false);
      expect(s.scenario.disruptions[0]).toMatchObject({ type: "supplier_outage", target: "S1", start: 10, duration: 10 });
    }
    expect(legacy.network.hash).toBe(agent.network.hash);                                               // same network, same topology hash
    expect(legacy.network.scenario.name).toBe("legacy run");
    expect(legacy.network.scenario.policy.engine).not.toBe("agent");
    expect(agent.network.scenario.name).toBe("agent run");
    expect(agent.network.scenario.policy.engine).toBe("agent");
    expect(agent.network.scenario.seed).toBe(11);

    // ---- editing the network afterwards changes neither snapshot nor result
    const before = JSON.stringify([legacy, agent, await json(await request.get(`${API}/runs/${agentId}/decisions?limit=2000`))]);
    await page.goto(`/#/networks/${id}`);
    await page.locator(".nodelist").getByRole("button", { name: /^S1 / }).click();
    await page.getByLabel(/^Capacity/).fill("5");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText(/^Saved at /)).toBeVisible();
    expect(((await json(await request.get(`${API}/networks/${id}`))) as Net).nodes.find((n) => n.key === "S1")!.capacity).toBe(5);
    const after = JSON.stringify([await json(await request.get(`${API}/runs/${legacyId}`)), await json(await request.get(`${API}/runs/${agentId}`)),
      await json(await request.get(`${API}/runs/${agentId}/decisions?limit=2000`))]);
    expect(after).toBe(before);
    // ... and the run view still draws the network as it ran
    await page.goto(`/#/runs/${agentId}`);
    await expect(page.getByRole("heading", { name: new RegExp(`^Run #${agentId} —`) })).toBeVisible();
    await expect(page.getByText(/as it was when this run executed/)).toBeVisible();
    await expect(page.getByRole("group", { name: "Supply chain network" }).getByRole("button", { name: /^S2 / })).toBeVisible();
  });
});

test.describe("Phase 4: duplicate connections in a real browser", () => {
  test("a duplicate connection is rejected with an explanation, the original lane is untouched, and the graph stays usable", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await page.goto(`/#/networks/${net.id}?view=canvas`);
    await expect(rfNode(page, "M1")).toBeVisible();
    const lanes = () => page.locator(".react-flow__edge").count();
    const start = await lanes();
    expect(start).toBe(9);

    // give the existing lane distinctive values first, so "unchanged" means something
    await rfEdge(page, "S1>M1").locator("path").first().click({ force: true }).catch(() => undefined);
    await page.locator(".lane-label", { hasText: "3d" }).first().click();
    const side = page.getByRole("complementary", { name: "Details of the selection" });
    await side.getByLabel(/^Lead time/).fill("7");
    await side.getByLabel(/^Lane capacity/).fill("123");
    await expect(page.locator(".lane-label", { hasText: "7d" })).toBeVisible();

    // attempt the duplicate with the real mouse (S1's outgoing dot to M1's incoming dot)
    await dragConnect(page, "S1", "M1");
    const notice = page.getByRole("status").filter({ hasText: /Cannot connect S1 → M1/ });
    await expect(notice).toContainText("S1 already supplies M1");
    expect(await lanes()).toBe(start);                                               // nothing added
    await expect(page.locator(".lane-label", { hasText: "7d" })).toHaveCount(1);     // the original lane kept its values
    await expect(rfEdge(page, "S1>M1")).toHaveAttribute("aria-label", /lead time 7 days.*capacity 123 per day/);

    // the forms agree: exactly one S1 -> M1 lane, with the edited values
    await page.getByRole("tab", { name: "Forms" }).click();
    await expect(page.getByRole("button", { name: "S1 → M1" })).toHaveCount(1);
    await expect(page.getByLabel("Lead time (days) for S1 to M1")).toHaveValue("7");
    await expect(page.getByLabel("Lane capacity (units/day) for S1 to M1")).toHaveValue("123");
    await page.getByRole("tab", { name: "Canvas" }).click();

    // the graph is still usable: move a node, make a valid connection, and the explanation goes away
    await dragNode(page, "W1", 20, 30);
    await rfNode(page, "W1").locator(".sn-name").click();
    expect((await positionFields(page)).x).toBeGreaterThan(0);
    await dragConnect(page, "S1", "W1");                                             // a different, valid lane (skips the manufacturer)
    await expect(rfEdge(page, "S1>W1")).toBeAttached();
    expect(await lanes()).toBe(start + 1);
    await expect(notice).toHaveCount(0);
    await expect(page.getByText("Unsaved changes")).toBeVisible();
    await saveButton(page).click();
    await expect(page.getByText(/^Saved at /)).toBeVisible();
    const saved: Net = await (await request.get(`${API}/networks/${net.id}`)).json();
    expect(saved.lanes.filter((l) => l.source === "S1" && l.target === "M1")).toEqual([expect.objectContaining({ lead_time: 7, capacity: 123 })]);
    expect(saved.lanes).toHaveLength(start + 1);
    expect(saved.ready).toBe(true);
    void canvas;
  });

  test("the same duplicate attempt from the form is refused too, and both views still agree", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await page.goto(`/#/networks/${net.id}`);
    await page.getByLabel("From (supplies)").selectOption({ value: "S1" });
    await page.getByLabel("To (receives)").selectOption({ value: "M1" });
    await expect(page.getByText("S1 already supplies M1")).toBeVisible();
    await expect(page.getByRole("button", { name: "Add connection" })).toBeDisabled();
    await page.getByRole("tab", { name: "Canvas" }).click();
    await expect(page.locator(".react-flow__edge")).toHaveCount(9);
  });
});

test.describe("Phase 4: history survives edits and archiving, for both engines", () => {
  test("legacy and agent runs, their traces and their comparison are identical after an edit and after archiving", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    const mk = async (name: string, engine: "agent" | "legacy") => {
      const sc = await json(await request.post(`${API}/scenarios`, { data: { network_id: net.id, name, horizon: 40, seed: 5, policy: { engine },        // explicit: a scenario without an engine now runs the agent engine

        disruptions: [{ type: "supplier_outage", start: 10, duration: 10, target: "S1" }] } }));
      return json(await request.post(`${API}/scenarios/${sc.id}/run`));
    };
    const legacy = await mk("hist legacy", "legacy");
    const agent = await mk("hist agent", "agent");
    const snapshotOfEverything = async () => JSON.stringify([
      await json(await request.get(`${API}/runs/${legacy.id}`)), await json(await request.get(`${API}/runs/${agent.id}`)),
      await json(await request.get(`${API}/runs/${agent.id}/decisions?limit=2000`)), await json(await request.get(`${API}/runs/${agent.id}/events?limit=5000`)),
      await json(await request.post(`${API}/compare`, { data: { run_ids: [legacy.id, agent.id] } })),
    ]);
    const before = await snapshotOfEverything();

    // edit through the canvas (move + structural change), then archive through the UI
    await page.goto(`/#/networks/${net.id}?view=canvas`);
    await dragNode(page, "W1", 40, 40);
    await rfNode(page, "M1").locator(".sn-name").click();
    await page.getByRole("complementary", { name: "Details of the selection" }).getByLabel(/^Capacity/).fill("10");
    await saveButton(page).click();
    await expect(page.getByText(/^Saved at /)).toBeVisible();
    expect(await snapshotOfEverything()).toBe(before);

    await page.getByRole("button", { name: "Delete network…" }).click();
    await expect(page.getByRole("alertdialog")).toContainText("2 simulation runs");
    await page.getByRole("alertdialog").getByRole("button", { name: "Archive network" }).click();
    await expect(page.getByText(/It is read-only: it cannot be edited or simulated/)).toBeVisible();
    expect(await snapshotOfEverything()).toBe(before);

    // archived: read-only everywhere, but history is fully usable from the UI
    expect((await request.put(`${API}/networks/${net.id}`, { data: { name: "x", nodes: net.nodes, lanes: net.lanes } })).status()).toBe(409);
    expect((await request.post(`${API}/scenarios`, { data: { network_id: net.id, name: "n", horizon: 20 } })).status()).toBe(409);
    await page.getByRole("checkbox", { name: `Select run ${legacy.id}` }).check();
    await page.getByRole("checkbox", { name: `Select run ${agent.id}` }).check();
    await page.getByRole("button", { name: /Compare selected \(2\)/ }).click();
    await expect(page.getByRole("heading", { name: /Scenario comparison/ })).toBeVisible();
    const row = page.getByRole("row").filter({ hasText: "hist agent" });
    await row.getByRole("button", { name: "View" }).click();
    await expect(page.getByRole("heading", { name: "Agent decision trace" })).toBeVisible();
    await expect(traceOf(page.locator("body")).locator(".dec").first()).toBeVisible();
    // the legacy run opens too, from its own snapshot
    await page.goBack().catch(() => undefined);
    await page.goto(`/#/runs/${legacy.id}`);
    await expect(page.getByRole("heading", { name: new RegExp(`^Run #${legacy.id} —`) })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Agent decision trace" })).toHaveCount(0);
    expect(await snapshotOfEverything()).toBe(before);
  });
});

test.describe("Phase 4: lazy loading", () => {
  test("the designer and the graph library are only downloaded when they are needed", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    const loaded: string[] = [];
    page.on("request", (r) => { if (/\/src\/(designer\/|Root)|@xyflow|xyflow_react/.test(r.url())) loaded.push(r.url()); });
    const has = (re: RegExp) => loaded.some((u) => re.test(u));

    await page.goto("/#/simulate");                                                      // the simulation page needs neither
    await expect(page.getByRole("heading", { name: "Scenario builder" })).toBeVisible();
    expect(has(/designer\/pages|NetworkDesigner/)).toBe(false);
    expect(has(/xyflow/)).toBe(false);

    await page.goto(`/#/networks/${net.id}`);                                            // the form designer needs its pages, not the graph library
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    expect(has(/designer\/pages|NetworkDesigner/)).toBe(true);
    expect(has(/designer\/canvas\/Canvas|xyflow/)).toBe(false);

    await page.getByRole("tab", { name: "Canvas" }).click();                              // opening the canvas loads it
    await expect(page.locator(".react-flow__node").first()).toBeVisible();
    expect(has(/designer\/canvas\/Canvas|xyflow/)).toBe(true);
  });
});

test.describe("Phase 4: duplicating a network", () => {
  test("Duplicate creates an independent copy with the same structure and layout, and leaves the original alone", async ({ page, request }) => {
    const net = await sampleViaApi(request);
    await page.goto(`/#/networks/${net.id}`);
    await expect(page.getByRole("heading", { name: "Edit network" })).toBeVisible();
    await page.getByRole("button", { name: "Duplicate" }).click();
    await expect(page.getByLabel("Network name")).toHaveValue(`Copy of ${net.name}`);
    const copyId = idFromUrl(page);
    expect(copyId).not.toBe(net.id);
    const [orig, copy]: Net[] = [await json(await request.get(`${API}/networks/${net.id}`)), await json(await request.get(`${API}/networks/${copyId}`))];
    const strip = (n: Net) => JSON.stringify({ nodes: n.nodes, lanes: n.lanes });
    // the copy is the same network: every stored value is kept (the copy additionally spells out defaults and gets a layout) ...
    expect(copy.nodes.map((n) => n.key)).toEqual(orig.nodes.map((n) => n.key));
    orig.nodes.forEach((n, i) => expect(copy.nodes[i]).toMatchObject(n));
    orig.lanes.forEach((l, i) => expect(copy.lanes[i]).toMatchObject(l));
    expect(copy.nodes.every((n) => Number.isInteger(n.x) && Number.isInteger(n.y))).toBe(true);
    expect(copy.ready).toBe(true);
    // ... so simulating both gives runs with the same topology hash (and the layout is irrelevant to it)
    const hashOf = async (nid: number) => {
      const sc = await json(await request.post(`${API}/scenarios`, { data: { network_id: nid, name: "h", horizon: 10, seed: 1 } }));
      return (await json(await request.post(`${API}/scenarios/${sc.id}/run`))).network_hash;
    };
    expect(await hashOf(copyId)).toBe(await hashOf(net.id));
    await page.getByLabel("Network name").fill("Edited copy");                           // editing the copy never touches the original
    await page.locator(".nodelist").getByRole("button", { name: /^S1 / }).click();
    await page.getByLabel(/^Capacity/).fill("17");
    await saveButton(page).click();
    await expect(page.getByText(/^Saved at /)).toBeVisible();
    const origAfter: Net = await json(await request.get(`${API}/networks/${net.id}`));
    expect(strip(origAfter)).toBe(strip(orig));
    expect(origAfter.name).toBe(net.name);
  });
});
