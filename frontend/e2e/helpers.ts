import { expect, type Locator, type Page } from "@playwright/test";

export const API = "http://127.0.0.1:8101/api";

/** Open the app and create a fresh sample network (each test gets its own network, so histories never mix). */
export async function loadSample(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /load sample network/i }).click();
  await expect(page.getByRole("heading", { name: "Scenario builder" })).toBeVisible();
}

export async function configure(page: Page, o: { name?: string; horizon?: number; seed?: number; signalling?: "explicit" | "silent" }) {
  if (o.name !== undefined) await page.getByLabel("Name", { exact: true }).fill(o.name);
  if (o.horizon !== undefined) await page.getByLabel("Horizon (days)").fill(String(o.horizon));
  if (o.seed !== undefined) await page.getByLabel("Seed", { exact: true }).fill(String(o.seed));
  if (o.signalling) await page.getByRole("combobox", { name: "Failure signalling" }).selectOption(o.signalling);
}

/** Adds a supplier outage on S1 (the form's default target). */
export async function addOutage(page: Page, o: { start: number; days: number }) {
  await page.getByRole("button", { name: "+ Add disruption" }).click();
  await page.getByLabel("start day").fill(String(o.start));
  await page.getByLabel("days", { exact: true }).fill(String(o.days));
}

/** Click "Run simulation" and return the new run's id once its results are on screen. */
export async function runSimulation(page: Page): Promise<number> {
  await page.getByRole("button", { name: /run simulation/i }).click();
  const heading = page.getByRole("heading", { name: /^Run #\d+ —/ });
  await expect(heading).toBeVisible();
  const text = await heading.innerText();
  return Number(/^Run #(\d+)/.exec(text)![1]);
}

export const resultsSection = (page: Page, id: number): Locator =>
  page.getByRole("heading", { name: new RegExp(`^Run #${id} `) }).locator("xpath=ancestor::section[1]");

export const traceOf = (results: Locator): Locator => results.locator(".trace");

/** An outage of S1 from day 10 for 15 days on the agent engine; the run used by the decision-trace workflows. */
export async function createOutageRun(page: Page, horizon = 40, seed = 7): Promise<number> {
  await loadSample(page);
  await configure(page, { name: "E2E outage", horizon, seed });
  await addOutage(page, { start: 10, days: 15 });
  return runSimulation(page);
}

export const noHorizontalOverflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);

/** Empty when the page fits the viewport; otherwise describes the elements that stick out (for a useful failure message). */
export const overflowingElements = (page: Page) =>
  page.evaluate(() => {
    const de = document.documentElement;
    if (de.scrollWidth <= de.clientWidth) return [] as string[];
    return [...document.querySelectorAll("body *")]
      .filter((e) => e.getBoundingClientRect().right > de.clientWidth + 0.5 && !e.closest(".tablewrap, .feed"))
      .slice(0, 6)
      .map((e) => `${e.tagName.toLowerCase()}.${(e as HTMLElement).className || ""} right=${Math.round(e.getBoundingClientRect().right)} (viewport ${de.clientWidth})`);
  });
