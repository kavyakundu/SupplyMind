import { expect, test } from "@playwright/test";
import { API, configure, loadSample, resultsSection } from "./helpers";

/** PC-07: background runs in a real browser against the real backend and its real worker threads. */
type ApiJob = { id: number; status: string; run_id: number | null; progress: { day: number; total: number }; error: { code: string } | null; network_id: number };

const latestJob = async (request: import("@playwright/test").APIRequestContext): Promise<ApiJob> =>
  ((await (await request.get(`${API}/jobs?limit=1`)).json()) as ApiJob[])[0];

/** Large networks created by these tests. They are removed (or archived, when they have runs) afterwards: every later test loads the
 *  network list, and two 185-node networks in it make every page load, and so the rest of the suite, much slower. */
const createdNetworks: number[] = [];

/** A 456-lane network (a known slow case): its 365-day agent run takes several seconds, long enough to watch and to cancel. */
async function largeNetwork(request: import("@playwright/test").APIRequestContext): Promise<number> {
  const tpl = await (await request.post(`${API}/networks/from-template/four_tier`)).json();
  const proto: Record<string, any> = Object.fromEntries(tpl.nodes.map((n: any) => [n.type, n]));
  const tiers = ["supplier", "manufacturer", "warehouse", "distributor", "retailer"];
  const counts = [40, 30, 15, 40, 60];
  const keys: Record<string, string[]> = {};
  const nodes: any[] = [];
  tiers.forEach((t, ti) => {
    keys[t] = [];
    for (let i = 0; i < counts[ti]; i++) {
      const n = { ...proto[t], key: `${t.slice(0, 3).toUpperCase()}${i}`, x: null, y: null, ...(t === "retailer" ? { demand_mean: 5 } : {}) };
      n.name = n.key; nodes.push(n); keys[t].push(n.key);
    }
  });
  const lanes: any[] = [];
  for (let k = 0; k + 1 < tiers.length; k++) {
    const a = keys[tiers[k]], b = keys[tiers[k + 1]];
    b.forEach((tgt, j) => { for (let f = 0; f < Math.min(3, a.length); f++) lanes.push({ ...tpl.lanes[0], source: a[(j + f) % a.length], target: tgt }); });
    a.forEach((src, j) => { if (!lanes.some((l) => l.source === src)) lanes.push({ ...tpl.lanes[0], source: src, target: b[j % b.length] }); });
  }
  const r = await request.post(`${API}/networks`, { data: { name: "E2E large network", description: "", nodes, lanes } });
  expect(r.status()).toBe(201);
  const id = (await r.json()).id as number;
  createdNetworks.push(id);
  return id;
}

async function openNetwork(page: import("@playwright/test").Page, id: number) {
  await page.goto("/");
  await expect(page.getByRole("combobox", { name: "Select network" })).toBeVisible();
  await page.getByRole("combobox", { name: "Select network" }).selectOption(String(id));
  await expect(page.getByRole("heading", { name: "Scenario builder" })).toBeVisible();
}

test.describe("PC-07: background simulation runs", () => {
  test.afterEach(async ({ request }) => {
    for (const id of createdNetworks.splice(0)) await request.delete(`${API}/networks/${id}`);
  });

  test("a long run is queued, shown running with progress, survives a reload, and its result opens normally", async ({ page, request }) => {
    test.setTimeout(120_000);
    const nid = await largeNetwork(request);
    await openNetwork(page, nid);
    await configure(page, { name: "E2E long job", horizon: 365, seed: 5 });
    await page.getByRole("button", { name: /run simulation/i }).click();

    const jobs = page.getByRole("region", { name: "Background jobs" });
    await expect(jobs).toBeVisible();
    const job = await latestJob(request);
    await expect(jobs.getByRole("row", { name: new RegExp(`#${job.id}\\b`) })).toBeVisible();
    // the button is not blocked and the run is not on screen yet (it is still running or just finished)
    await expect(page.getByRole("button", { name: /run simulation/i })).toBeEnabled();

    // leave and come back: the job is still known to the server and is shown again
    await page.reload();
    await expect(page.getByRole("region", { name: "Background jobs" })).toBeVisible();
    const row = page.getByRole("row", { name: new RegExp(`#${job.id}\\b`) });
    await expect(row).toBeVisible();

    await expect(row.getByText("Completed", { exact: true })).toBeVisible({ timeout: 55_000 });
    const done = (await (await request.get(`${API}/jobs/${job.id}`)).json()) as ApiJob;
    expect(done.status).toBe("completed");
    expect(done.progress.day).toBe(365);
    expect(done.run_id).not.toBeNull();

    // the finished run is in the normal history and opens like any other run
    await expect(page.getByRole("checkbox", { name: `Select run ${done.run_id}` })).toBeVisible();
    await row.getByRole("button", { name: `Open run #${done.run_id}` }).click();
    const results = resultsSection(page, done.run_id!);
    await expect(results.locator(".kpi", { hasText: "Fill rate" }).first()).toBeVisible();
    const run = await (await request.get(`${API}/runs/${done.run_id}`)).json();
    expect(run.timeseries).toHaveLength(365);
    expect(await results.locator(".kpi", { hasText: "Fill rate" }).locator(".kv").first().innerText()).toBe(`${(run.metrics.fill_rate * 100).toFixed(1)}%`);
    const c = run.metrics.conservation;
    expect(c.initial_stock + c.supplied).toBe(c.served + c.final_stock + c.in_transit + c.conversion_difference);
  });

  test("a running job can be cancelled; it ends cancelled and leaves no run behind", async ({ page, request }) => {
    test.setTimeout(120_000);
    const nid = await largeNetwork(request);
    await openNetwork(page, nid);
    await configure(page, { name: "E2E cancel me", horizon: 365, seed: 6 });
    const before = (await (await request.get(`${API}/runs?network_id=${nid}`)).json()).length;
    await page.getByRole("button", { name: /run simulation/i }).click();
    await expect(page.getByRole("region", { name: "Background jobs" })).toBeVisible();        // the job exists on the server now
    const job = await latestJob(request);
    const row = page.getByRole("row", { name: new RegExp(`#${job.id}\\b`) });
    await expect(row.getByRole("progressbar")).toBeVisible({ timeout: 20_000 });              // it is running
    await row.getByRole("button", { name: `Cancel job ${job.id}` }).click();
    await expect(row.getByText("Cancelled", { exact: true })).toBeVisible({ timeout: 30_000 });                 // stopped by the worker, well before the end
    const after = (await (await request.get(`${API}/jobs/${job.id}`)).json()) as ApiJob;
    expect(after.status).toBe("cancelled");
    expect(after.progress.day).toBeLessThan(365);
    expect(after.run_id).toBeNull();
    expect((await (await request.get(`${API}/runs?network_id=${nid}`)).json()).length).toBe(before);
    await expect(row.getByRole("button", { name: `Retry job ${job.id}` })).toBeVisible();
  });

  test("editing the network after submitting does not change the run (snapshot), through the real stack", async ({ page, request }) => {
    await loadSample(page);
    await configure(page, { name: "E2E snapshot", horizon: 400, seed: 8 });
    await page.getByRole("button", { name: /run simulation/i }).click();
    await expect(page.getByRole("region", { name: "Background jobs" })).toBeVisible();
    const job = await latestJob(request);
    // edit the live network right away: a retailer's demand becomes huge
    const net = await (await request.get(`${API}/networks/${job.network_id}`)).json();
    const nodes = net.nodes.map((n: any) => (n.type === "retailer" ? { ...n, demand_mean: n.demand_mean * 20 } : n));
    const put = await request.put(`${API}/networks/${job.network_id}`, { data: { name: "Edited after submit", description: "", nodes, lanes: net.lanes } });
    expect(put.ok()).toBeTruthy();
    await expect.poll(async () => ((await (await request.get(`${API}/jobs/${job.id}`)).json()) as ApiJob).status, { timeout: 55_000 }).toBe("completed");
    const done = (await (await request.get(`${API}/jobs/${job.id}`)).json()) as ApiJob;
    const run = await (await request.get(`${API}/runs/${done.run_id}`)).json();
    expect(run.network.name).not.toBe("Edited after submit");
    const retailer = run.network.nodes.find((n: any) => n.type === "retailer");
    const original = net.nodes.find((n: any) => n.key === retailer.key);
    expect(retailer.demand_mean).toBe(original.demand_mean);
  });
});
