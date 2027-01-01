import { expect, test, type Page } from "@playwright/test";
import { createRequire } from "node:module";
import { addOutage, API, configure, loadSample, overflowingElements } from "./helpers";

/** PC-08: Monte Carlo and paired-baseline experiments in a real browser against the real backend and its worker threads. */
const axePath = createRequire(import.meta.url).resolve("axe-core");
async function axeViolations(page: Page) {
  await page.addScriptTag({ path: axePath });
  return page.evaluate(async () => {
    // @ts-expect-error axe is injected into the page
    const r = await window.axe.run(document.body);
    return r.violations.map((v: { id: string; impact: string; help: string; nodes: { html: string }[] }) =>
      `${v.id} (${v.impact}): ${v.help} :: ${v.nodes.slice(0, 2).map((n) => n.html.slice(0, 90)).join(" | ")}`);
  });
}

const card = (page: Page) => page.getByRole("region", { name: "Monte Carlo experiments" });
type ApiBatch = { id: number; status: string; progress: { completed: number; cancelled: number; total: number }; results: any };
const latestBatch = async (request: import("@playwright/test").APIRequestContext): Promise<ApiBatch> => {
  const list = await (await request.get(`${API}/batches?limit=1`)).json();
  return (await request.get(`${API}/batches/${list[0].id}`)).json();
};

test.describe("PC-08: Monte Carlo experiments", () => {
  test("a paired experiment runs to completion and the page shows what the API computed", async ({ page, request }) => {
    await loadSample(page);
    await configure(page, { name: "E2E paired", horizon: 40 });
    await page.getByRole("button", { name: "+ Add disruption" }).click();                   // outage of S1 from the builder's defaults (day 20, 30 days)
    await page.getByRole("combobox", { name: "Target node" }).selectOption({ label: "All suppliers" });   // both suppliers fail: a real impact
    await page.getByLabel("start day").fill("10");
    await page.getByLabel("days", { exact: true }).fill("25");
    const c = card(page);
    await c.getByLabel("Number of trials").fill("8");
    await c.getByLabel("First seed").fill("1");
    await c.getByRole("button", { name: /run experiment/i }).click();

    await expect(c.getByText("8 of 8 trials completed.")).toBeVisible({ timeout: 60_000 });          // the statistics of the finished batch
    await expect(c.getByRole("table", { name: "Monte Carlo batches" }).getByText("Completed")).toBeVisible();
    const batch = await latestBatch(request);
    expect(batch.status).toBe("completed");
    expect(batch.progress.completed).toBe(8);
    const fill = batch.results.metrics.fill_rate;

    // the numbers on the page are the numbers of the API
    const trow = c.getByRole("table", { name: "Treatment summary" }).getByRole("row", { name: /^Fill rate/ });
    await expect(trow).toContainText(`${(fill.treatment.mean * 100).toFixed(1)}%`);
    const prow = c.getByRole("table", { name: "Paired differences" }).getByRole("row", { name: /^Fill rate/ });
    await expect(prow).toContainText(`${(fill.paired.diff.mean * 100).toFixed(1)}`);
    await expect(prow).toContainText(`${fill.paired.better} better, ${fill.paired.worse} worse, ${fill.paired.ties} equal`);

    // physical and statistical sanity of the real engines' output
    expect(fill.baseline.mean).toBeGreaterThan(fill.treatment.mean);                         // an outage lowers service
    expect(fill.paired.diff.mean).toBeLessThan(0);
    expect(fill.paired.diff.ci.high).toBeLessThan(0);
    expect(batch.results.pairing_check.identical_total_demand).toBe(8);                      // same seed -> same demand in both arms
    await expect(c.getByText("Demand matching: 8 of 8 pairs have identical total demand")).toBeVisible();
    await expect(c.getByRole("list", { name: "Notes on these results" })).toContainText("very unreliable");

    // every trial is listed with its seed and can be reproduced as an ordinary run
    const trials = c.getByRole("table", { name: "Trials" });
    await expect(trials.getByRole("row")).toHaveCount(9);
    await c.getByRole("button", { name: "Re-run as job, trial 3" }).click();
    await expect(page.getByRole("region", { name: "Background jobs" })).toBeVisible();
    const jobs = await (await request.get(`${API}/jobs?limit=1`)).json();
    expect(jobs[0].seed).toBe(4);                                                            // trial 3 of seeds 1..8

    expect(await axeViolations(page)).toEqual([]);
  });

  test("a long batch can be cancelled: finished trials are kept, the rest never run", async ({ page, request }) => {
    test.setTimeout(120_000);
    await loadSample(page);
    await configure(page, { name: "E2E cancel batch", horizon: 1000 });
    await addOutage(page, { start: 10, days: 400 });
    const c = card(page);
    await c.getByLabel("Number of trials").fill("200");
    await c.getByRole("button", { name: /run experiment/i }).click();
    const progress = c.getByRole("progressbar", { name: /Batch \d+ progress/ });
    await expect(progress).toBeVisible();
    await expect(c.getByText(/[1-9]\d* of 200 trials/).first()).toBeVisible({ timeout: 60_000 });      // at least one trial finished
    await c.getByRole("button", { name: /^Cancel batch/ }).click();
    await expect(c.getByRole("table", { name: "Monte Carlo batches" }).getByText("Cancelled", { exact: true }).first()).toBeVisible({ timeout: 30_000 });   // the BATCH badge (a trial row can read "Cancelled" while the batch is still stopping its running trials)
    const b = await latestBatch(request);
    expect(b.status).toBe("cancelled");
    expect(b.progress.completed).toBeGreaterThan(0);
    expect(b.progress.cancelled).toBeGreaterThan(0);
    expect(b.progress.completed + b.progress.cancelled).toBe(200);
    expect(b.results.partial).toBe(true);
    expect(b.results.trials_completed).toBe(b.progress.completed);                          // statistics describe exactly the finished trials
    await expect(c.getByText(/PARTIAL RESULT/)).toBeVisible();
  });

  test("an ordinary run still works and finishes while a batch is running", async ({ page, request }) => {
    test.setTimeout(120_000);
    await loadSample(page);
    await configure(page, { name: "E2E interference", horizon: 1000 });
    await addOutage(page, { start: 10, days: 400 });
    const c = card(page);
    await c.getByLabel("Number of trials").fill("60");
    await c.getByRole("button", { name: /run experiment/i }).click();
    await expect(c.getByRole("progressbar", { name: /Batch \d+ progress/ })).toBeVisible();
    await configure(page, { name: "E2E ordinary", horizon: 30 });
    await page.getByRole("button", { name: /run simulation/i }).click();
    await expect(page.getByRole("heading", { name: /^Run #\d+ —/ })).toBeVisible({ timeout: 30_000 });      // the job ran while trials were pending
    const b = await latestBatch(request);
    expect(["queued", "running"]).toContain(b.status);                                        // ... and the batch had not finished yet
    await c.getByRole("button", { name: /^Cancel batch/ }).click();                         // do not leave work behind for the next tests
    await expect.poll(async () => (await latestBatch(request)).status, { timeout: 30_000 }).toBe("cancelled");
  });

  test("the experiment card fits a 375px screen without horizontal scrolling", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 });
    await loadSample(page);
    await card(page).scrollIntoViewIfNeeded();
    expect(await overflowingElements(page)).toEqual([]);
  });
});
