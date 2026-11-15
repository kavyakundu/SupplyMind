import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { API } from "./helpers";

type Net = { id: number; name: string; nodes: any[]; lanes: any[]; ready: boolean; archived: boolean };
export type { Net };

export const rfNode = (page: Page, key: string): Locator => page.locator(`.react-flow__node[data-id="${key}"]`);
export const rfEdge = (page: Page, id: string): Locator => page.locator(`.react-flow__edge[data-id="${id}"]`);
export const idFromUrl = (page: Page) => Number(/#\/networks\/(\d+)/.exec(page.url())![1]);
export const centre = async (l: Locator) => { const b = (await l.boundingBox())!; return { x: b.x + b.width / 2, y: b.y + b.height / 2 }; };
export const saveButton = (page: Page) => page.getByRole("button", { name: /^(Save network|Save changes|Save as draft)$/ });
export const canvas = (page: Page) => page.locator(".canvas");

export async function openCanvas(page: Page, hash = "/#/networks/new") {
  await page.goto(hash);
  await page.getByRole("tab", { name: "Canvas" }).click();
  await expect(page.getByRole("region", { name: "Network canvas" })).toBeVisible();
}
/** Drag a node type from the toolbar onto the canvas at (x, y) relative to the canvas. */
export async function dropNode(page: Page, type: string, x: number, y: number) {
  await page.getByRole("button", { name: `Add ${type}`, exact: true }).dragTo(canvas(page), { targetPosition: { x, y } });
}
/** Drag from a node's outgoing handle to another node's incoming handle with the real mouse. */
export async function dragConnect(page: Page, from: string, to: string) {
  const a = await centre(rfNode(page, from).locator(".react-flow__handle.source"));
  const b = await centre(rfNode(page, to).locator(".react-flow__handle.target"));
  await page.mouse.move(a.x, a.y);
  await page.mouse.down();
  await page.mouse.move((a.x + b.x) / 2, (a.y + b.y) / 2, { steps: 6 });
  await page.mouse.move(b.x, b.y, { steps: 6 });
  await page.mouse.up();
}
export async function dragNode(page: Page, key: string, dx: number, dy: number) {
  const c = await centre(rfNode(page, key).locator(".sn-name"));
  await page.mouse.move(c.x, c.y);
  await page.mouse.down();
  await page.mouse.move(c.x + dx / 2, c.y + dy / 2, { steps: 5 });
  await page.mouse.move(c.x + dx, c.y + dy, { steps: 5 });
  await page.mouse.up();
}
export async function sampleViaApi(request: APIRequestContext): Promise<Net> {
  return (await request.post(`${API}/networks/from-template/four_tier`)).json();
}
/** The inspector's X/Y fields of the selected node (the forms' view of the node's saved position). */
export async function positionFields(page: Page) {
  await page.locator("summary", { hasText: "Canvas position" }).evaluate((el) => { (el.parentElement as HTMLDetailsElement).open = true; });
  return { x: Number(await page.getByLabel(/^Canvas position X/).inputValue()), y: Number(await page.getByLabel(/^Canvas position Y/).inputValue()) };
}
