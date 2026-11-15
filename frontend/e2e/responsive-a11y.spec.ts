import { expect, test, type Page } from "@playwright/test";
import { createRequire } from "node:module";
import { configure, createOutageRun, loadSample, overflowingElements, resultsSection, runSimulation, traceOf } from "./helpers";

const axePath = createRequire(import.meta.url).resolve("axe-core");

/** Run axe-core inside the real browser (so colour contrast and layout-dependent rules ARE evaluated). */
async function axeViolations(page: Page) {
  await page.addScriptTag({ path: axePath });
  return page.evaluate(async () => {
    // @ts-expect-error axe is injected into the page
    const r = await window.axe.run(document.body);
    return r.violations.map((v: { id: string; impact: string; help: string; nodes: { html: string }[] }) =>
      `${v.id} (${v.impact}): ${v.help} :: ${v.nodes.slice(0, 2).map((n) => n.html.slice(0, 90)).join(" | ")}`);
  });
}

test.describe("keyboard operation and visible focus in a real browser", () => {
  test("Tab reaches a graph node with a visible focus indicator and Enter selects it", async ({ page }) => {
    const id = await createOutageRun(page);
    const results = resultsSection(page, id);
    await results.getByRole("slider", { name: "Simulation day" }).focus();
    await page.keyboard.press("Tab");                                          // slider -> first graph node
    await expect(page.locator(":focus")).toHaveAccessibleName(/^S1 /);          // the first node: S1
    const stroke = await page.evaluate(() => getComputedStyle(document.activeElement!.querySelector("rect")!).stroke);
    expect(stroke).toBe("rgb(14, 165, 233)");                                  // the accent focus ring (not the default/none stroke)
    await page.keyboard.press("Enter");
    await expect(traceOf(results).getByRole("combobox", { name: "Trace agent" })).toHaveValue("S1");
    await page.keyboard.press("Tab");
    await page.keyboard.press("Space");
    await expect(traceOf(results).getByRole("combobox", { name: "Trace agent" })).toHaveValue("S2");
  });

  test("form controls show a focus outline when focused with the keyboard", async ({ page }) => {
    await loadSample(page);
    await page.getByLabel("Name", { exact: true }).focus();
    await page.keyboard.press("Tab");                                          // Horizon
    const outline = await page.evaluate(() => {
      const s = getComputedStyle(document.activeElement!);
      return { style: s.outlineStyle, width: s.outlineWidth };
    });
    expect(outline.style).not.toBe("none");
    expect(outline.width).toBe("3px");
  });

  test("the decision-trace controls are reachable by Tab in order: agent, kind, day toggle", async ({ page }) => {
    const id = await createOutageRun(page);
    const trace = traceOf(resultsSection(page, id));
    await trace.getByRole("combobox", { name: "Trace agent" }).focus();
    await page.keyboard.press("Tab");
    await expect(trace.getByRole("combobox", { name: "Decision kind" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(trace.getByRole("checkbox", { name: /^Only day/ })).toBeFocused();
    await page.keyboard.press("Space");
    await expect(trace.getByRole("checkbox", { name: /^Only day/ })).toBeChecked();
  });
});

test.describe("accessibility audit in a real browser (axe-core, including colour contrast)", () => {
  test("start page, scenario builder, run view with decision trace", async ({ page }) => {
    await page.goto("/");
    const found: Record<string, string[]> = {};
    found.start = await axeViolations(page);
    await loadSample(page);
    await page.getByRole("button", { name: "+ Add disruption" }).click();
    found.builder = await axeViolations(page);
    await page.getByRole("button", { name: /run simulation/i }).click();
    await expect(page.getByRole("heading", { name: /^Run #\d+ —/ })).toBeVisible();
    await expect(page.locator(".trace .feed")).toHaveAttribute("aria-busy", "false");
    found.runView = await axeViolations(page);
    expect(found).toEqual({ start: [], builder: [], runView: [] });
  });
});

for (const width of [375, 320]) {
  test.describe(`layout at ${width}px wide`, () => {
    test.use({ viewport: { width, height: 800 } });

    test(`no horizontal overflow on any main screen (${width}px)`, async ({ page }) => {
      await page.goto("/");
      expect(await overflowingElements(page)).toEqual([]);
      await loadSample(page);
      await page.getByRole("button", { name: "+ Add disruption" }).click();
      expect(await overflowingElements(page)).toEqual([]);
      await configure(page, { name: "narrow", horizon: 40, seed: 7 });
      const id = await runSimulation(page);
      expect(await overflowingElements(page)).toEqual([]);
      const results = resultsSection(page, id);
      await results.getByRole("button", { name: /^M1 / }).click();
      await expect(traceOf(results).locator(".dec").first()).toBeVisible();
      expect(await overflowingElements(page)).toEqual([]);
      // a second run, then a comparison table
      await page.getByRole("button", { name: /run simulation/i }).click();
      await expect(page.getByRole("checkbox", { name: `Select run ${id + 1}` })).toBeVisible();
      await page.getByRole("checkbox", { name: `Select run ${id}` }).check();
      await page.getByRole("checkbox", { name: `Select run ${id + 1}` }).check();
      await page.getByRole("button", { name: /^Compare selected/ }).click();
      await expect(page.getByRole("heading", { name: /^Scenario comparison/ })).toBeVisible();
      expect(await overflowingElements(page)).toEqual([]);
    });

    test(`controls stay usable: trace filters and Load more are visible and clickable (${width}px)`, async ({ page }) => {
      const id = await createOutageRun(page, 60);
      const trace = traceOf(resultsSection(page, id));
      await trace.getByRole("combobox", { name: "Trace agent" }).selectOption("LOGISTICS");
      const more = trace.getByRole("button", { name: /^Load \d+ more$/ });
      await more.scrollIntoViewIfNeeded();
      await expect(more).toBeInViewport();
      const box = await more.boundingBox();
      expect(box!.width).toBeGreaterThanOrEqual(24);
      expect(box!.height).toBeGreaterThanOrEqual(24);
      await more.click();
      await expect(trace.locator(".dec")).not.toHaveCount(200);
    });
  });
}
