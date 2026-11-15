import { expect, test } from "@playwright/test";
import { API, configure, createOutageRun, loadSample, resultsSection, runSimulation, traceOf } from "./helpers";

type Decisions = { total: number; kinds: Record<string, number>; items: { day: number; agent: string; kind: string; reason: string }[] };

test.describe("Workflow 1: baseline simulation", () => {
  test("configure, run, and read results that agree with the API", async ({ page, request }) => {
    await loadSample(page);
    await expect(page.getByRole("group", { name: "Supply chain network" })).toBeVisible();
    await configure(page, { name: "E2E baseline", horizon: 40, seed: 7 });
    await expect(page.getByRole("combobox", { name: "Engine" })).toHaveValue("agent");

    const id = await runSimulation(page);
    const results = resultsSection(page, id);
    for (const label of ["Fill rate", "Stockout events", "Avg inventory", "Operating cost", "Gross profit", "Detection lag", "Resilience"]) {
      await expect(results.locator(".kpi .kl", { hasText: label }).first()).toBeVisible();
    }
    await expect(results.getByText("none (baseline)")).toBeVisible();
    await expect(results.getByRole("heading", { name: "Agent decision trace" })).toBeVisible();

    // what the user sees equals what the API computed
    const run = await (await request.get(`${API}/runs/${id}`)).json();
    const m = run.metrics;
    const shown = (label: string) => results.locator(".kpi", { hasText: label }).locator(".kv").first().innerText();
    expect(await shown("Fill rate")).toBe(`${(m.fill_rate * 100).toFixed(1)}%`);
    expect(await shown("Resilience")).toBe(m.resilience.score.toFixed(2));
    expect(m.engine).toBe("agent");
    expect(m.total_demand).toBeGreaterThan(0);
    expect(run.timeseries).toHaveLength(40);
    // physical sanity of the real engine's output: units are conserved
    const c = m.conservation;
    expect(c.initial_stock + c.supplied).toBe(c.served + c.final_stock + c.in_transit);
    await expect(page.getByRole("checkbox", { name: `Select run ${id}` })).toBeVisible();
  });

  test("the saved run survives a page reload and can be reopened", async ({ page }) => {
    await loadSample(page);
    await configure(page, { name: "Reload me", horizon: 30, seed: 3 });
    const id = await runSimulation(page);
    const fill = await resultsSection(page, id).locator(".kpi", { hasText: "Fill rate" }).locator(".kv").innerText();

    await page.reload();
    await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
    await expect(page.getByRole("heading", { name: /^Run #\d+ —/ })).toHaveCount(0);                // nothing open yet
    const row = page.getByRole("checkbox", { name: `Select run ${id}` }).locator("xpath=ancestor::tr");
    await expect(row).toContainText("Reload me");
    await row.getByRole("button", { name: "View" }).click();
    await expect(resultsSection(page, id).locator(".kpi", { hasText: "Fill rate" }).locator(".kv")).toHaveText(fill);
  });

  test("invalid configuration is blocked before anything is sent to the backend", async ({ page }) => {
    await loadSample(page);
    let posted = 0;
    page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/api/scenarios")) posted += 1; });
    await configure(page, { horizon: 0 });
    await expect(page.getByRole("status")).toHaveText("Horizon must be a whole number from 1 to 1000");
    await expect(page.getByRole("button", { name: /run simulation/i })).toBeDisabled();
    expect(posted).toBe(0);
    await configure(page, { horizon: 20 });
    await expect(page.getByRole("button", { name: /run simulation/i })).toBeEnabled();
  });
});

test.describe("Workflow 2: supplier outage and agent decisions", () => {
  test("the supplier fails on its own day, and the buyer discovers it later and says why", async ({ page, request }) => {
    const id = await createOutageRun(page);
    const results = resultsSection(page, id);
    await expect(results.getByText("Supplier outage S1 · day 10–25")).toBeVisible();
    const trace = traceOf(results);

    // 1. inspect the affected supplier
    await results.getByRole("button", { name: /^S1 / }).click();
    await expect(trace.getByRole("combobox", { name: "Trace agent" })).toHaveValue("S1");
    await trace.getByRole("combobox", { name: "Decision kind" }).selectOption("went_down");
    await expect(trace.locator(".dec")).toHaveCount(1);
    await expect(trace.locator(".dec .d")).toHaveText("d10");
    await expect(trace.locator(".dec .r")).toHaveText("plant unavailable");

    // 2. inspect the buyer that discovers the failure
    await results.getByRole("button", { name: /^M1 / }).click();
    await expect(trace.getByRole("combobox", { name: "Trace agent" })).toHaveValue("M1");
    await expect(trace.getByRole("combobox", { name: "Decision kind" })).toHaveValue("");           // filter resets with the agent
    await trace.getByRole("combobox", { name: "Decision kind" }).selectOption("detected_outage");
    const first = trace.locator(".dec").first();
    await expect(first.locator(".t")).toHaveText("detected_outage");
    await expect(first.locator(".r")).toContainText("S1 believed unavailable via");
    const day = Number((await first.locator(".d").innerText()).slice(1));
    expect(day).toBeGreaterThan(10);                                      // the buyer cannot know before the supplier fails

    // 3. the same history is what the API recorded
    const api: Decisions = await (await request.get(`${API}/runs/${id}/decisions`, { params: { agent: "M1", kind: "detected_outage" } })).json();
    expect(api.items[0].day).toBe(day);
    expect(await trace.locator(".dec").count()).toBe(api.total);
    await expect(trace.getByText(/^M1 believes:/)).toContainText(/S1 reliability/);
  });

  test("the network graph shows the supplier down only during the outage", async ({ page }) => {
    const id = await createOutageRun(page);
    const results = resultsSection(page, id);
    const slider = results.getByRole("slider", { name: "Simulation day" });
    const s1 = results.getByRole("button", { name: /^S1 / });
    await slider.fill("5");
    await expect(s1).not.toHaveAccessibleDescription(/supplier down/);
    await slider.fill("12");
    await expect(s1).toHaveAccessibleDescription(/supplier down$/);
    await expect(s1).toContainText("DOWN");
    await slider.fill("30");
    await expect(s1).not.toHaveAccessibleDescription(/supplier down/);
  });

  test("silent failures are discovered later than announced ones (information asymmetry)", async ({ page, request }) => {
    const lag: Record<string, number> = {};
    for (const mode of ["explicit", "silent"] as const) {
      await loadSample(page);
      await configure(page, { name: `E2E ${mode}`, horizon: 50, seed: 7, signalling: mode });
      await page.getByRole("button", { name: "+ Add disruption" }).click();
      await page.getByLabel("start day").fill("10");
      await page.getByLabel("days", { exact: true }).fill("20");
      const id = await runSimulation(page);
      const run = await (await request.get(`${API}/runs/${id}`)).json();
      lag[mode] = run.metrics.information.avg_detection_lag;
      await expect(resultsSection(page, id).locator(".kpi", { hasText: "Detection lag" }).locator(".kv")).toHaveText(`${lag[mode]}d`);
    }
    expect(lag.silent).toBeGreaterThan(lag.explicit);
  });
});

test.describe("Workflow 3: decision-trace interactions", () => {
  test("agent, kind filter, day-follow, scrubber and load-more behave together and match the API", async ({ page, request }) => {
    const id = await createOutageRun(page, 60);
    const results = resultsSection(page, id);
    const trace = traceOf(results);
    const rows = trace.locator(".dec");
    const footer = trace.getByText(/^Showing /);
    const get = async (params: Record<string, string>): Promise<Decisions> =>
      (await request.get(`${API}/runs/${id}/decisions`, { params: { limit: "2000", ...params } })).json();

    // select an agent with a long history
    await trace.getByRole("combobox", { name: "Trace agent" }).selectOption("LOGISTICS");
    const all = await get({ agent: "LOGISTICS" });
    expect(all.total).toBeGreaterThan(200);
    await expect(footer).toContainText(`Showing 200 of ${all.total}`);
    await expect(rows).toHaveCount(200);

    // change the kind filter
    await trace.getByRole("combobox", { name: "Decision kind" }).selectOption("standard");
    const standard = await get({ agent: "LOGISTICS", kind: "standard" });
    expect(standard.total).toBeGreaterThan(200);
    await expect(footer).toContainText(`Showing 200 of ${standard.total}`);
    await expect(rows.locator(".t").first()).toHaveText("standard");

    // load additional entries: the filter is preserved and nothing is duplicated
    await trace.getByRole("button", { name: `Load ${standard.total - 200} more` }).click();
    await expect(rows).toHaveCount(standard.total);
    await expect(footer).toContainText(`Showing ${standard.total} of ${standard.total}`);
    const kinds = new Set(await rows.locator(".t").allInnerTexts());
    expect([...kinds]).toEqual(["standard"]);
    await expect(trace.getByRole("button", { name: /^Load \d+ more$/ })).toHaveCount(0);
    const texts = await rows.allInnerTexts();
    expect(texts.map((t) => t.replace(/\s+/g, " "))).toEqual(standard.items.map((d) => `d${d.day} ${d.kind} ${d.reason}`));      // same entries, same order

    // follow the selected simulation day
    const slider = results.getByRole("slider", { name: "Simulation day" });
    await slider.fill("5");
    await trace.getByLabel("Only day 5 (follows the scrubber)").check();
    const day5 = await get({ agent: "LOGISTICS", kind: "standard", day_from: "5", day_to: "5" });
    await expect(rows).toHaveCount(day5.total);
    expect(day5.total).toBeGreaterThan(0);
    for (const d of await rows.locator(".d").allInnerTexts()) expect(d).toBe("d5");

    // moving the scrubber while following updates the trace
    await slider.fill("6");
    await expect(trace.getByLabel("Only day 6 (follows the scrubber)")).toBeChecked();
    const day6 = await get({ agent: "LOGISTICS", kind: "standard", day_from: "6", day_to: "6" });
    await expect(rows).toHaveCount(day6.total);
    for (const d of await rows.locator(".d").allInnerTexts()) expect(d).toBe("d6");

    // turning follow off restores the filtered history
    await trace.getByLabel("Only day 6 (follows the scrubber)").uncheck();
    await expect(rows).toHaveCount(200);
    await expect(footer).toContainText(`Showing 200 of ${standard.total}`);
  });

  test("selecting a different agent replaces the trace instead of showing the previous agent's decisions", async ({ page }) => {
    const id = await createOutageRun(page);
    const trace = traceOf(resultsSection(page, id));
    const rows = trace.locator(".dec");
    await trace.getByRole("combobox", { name: "Trace agent" }).selectOption("S1");
    await expect(trace.getByText(/^Showing (\d+) of \1$/)).toBeVisible();                       // whole history fits on one page
    await expect(rows.filter({ hasText: "plant unavailable" })).toHaveCount(1);
    await trace.getByRole("combobox", { name: "Trace agent" }).selectOption("R2");
    await expect(rows.filter({ hasText: "plant unavailable" })).toHaveCount(0);
    await expect(rows.locator(".t").first()).toHaveText("order");
    await expect(trace.getByText(/^R2 believes:/)).toBeVisible();
  });
});
