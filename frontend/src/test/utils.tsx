import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../App";
import { FakeBackend } from "./fakeBackend";

export type User = ReturnType<typeof userEvent.setup>;

export function renderApp() {
  const user = userEvent.setup();
  const view = render(<App />);
  return { user, ...view };
}

export const loadSample = async (user: User) => {
  await user.click(await screen.findByRole("button", { name: /load sample network/i }));
  await screen.findByRole("heading", { name: "Scenario builder" });
};

/** Render the app against a backend that already has the fixtures' saved history, and wait for the run table. */
export async function renderWithHistory(backend: FakeBackend) {
  backend.withHistory();
  const ctx = renderApp();
  await screen.findByRole("heading", { name: "Runs" });
  return ctx;
}

export const runsTable = () => within(screen.getByRole("heading", { name: "Runs" }).closest("section")!);
export const runRow = (id: number) => screen.getByRole("checkbox", { name: `Select run ${id}` }).closest("tr")!;
export const viewRun = async (user: User, id: number) => {
  await user.click(within(runRow(id)).getByRole("button", { name: "View" }));
  await screen.findByRole("heading", { name: new RegExp(`^Run #${id} `) });
};
export const pct = (x: number) => (x * 100).toFixed(1) + "%";
export const money = (x: number) => "$" + Math.round(x).toLocaleString();
