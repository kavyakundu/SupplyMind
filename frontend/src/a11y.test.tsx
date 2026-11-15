/**
 * Automated accessibility checks (axe-core in jsdom). These catch missing names/labels, invalid ARIA, duplicate ids,
 * bad table/list semantics, etc. They do NOT prove WCAG compliance: jsdom cannot evaluate colour contrast, layout,
 * focus order on screen, zoom/reflow or screen-reader behaviour. Narrow-viewport overflow is checked in Playwright.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import axe from "axe-core";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { FakeBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";
import { loadSample, renderApp, renderWithHistory, viewRun } from "./test/utils";

async function violations(root: Element = document.body) {
  const r = await axe.run(root, { rules: { "color-contrast": { enabled: false } } });         // not computable without layout/CSS
  return r.violations.map((v) => `${v.id} (${v.impact}): ${v.help}\n   ${v.nodes.slice(0, 3).map((n) => n.html.slice(0, 120)).join("\n   ")}`);
}
const expectClean = async (root?: Element) => expect(await violations(root)).toEqual([]);
const settled = () => waitFor(() => expect(document.querySelector(".trace .feed")).toHaveAttribute("aria-busy", "false"));

describe("accessibility: automated axe-core audits of each major state", () => {
  it("empty start page", async () => {
    new FakeBackend().install();
    renderApp();
    await screen.findByText("Load the sample network to begin.");
    await expectClean();
  });

  it("network loaded with the scenario builder, a disruption and the agent policy controls", async () => {
    new FakeBackend().install();
    const { user } = renderApp();
    await loadSample(user);
    await user.click(screen.getByRole("button", { name: "+ Add disruption" }));
    await expectClean();
  });

  it("validation message state", async () => {
    new FakeBackend().install();
    const { user } = renderApp();
    await loadSample(user);
    fireEvent.change(screen.getByLabelText("Horizon (days)"), { target: { value: "0" } });
    expect(screen.getByRole("status")).toBeInTheDocument();
    await expectClean();
  });

  it("agent run view with graph, panels, event feed and decision trace", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    await settled();
    await expectClean();
  });

  it("legacy run view", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 3);
    await expectClean();
  });

  it("run history with a comparison, including a warning", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await user.click(screen.getByRole("checkbox", { name: "Select run 1" }));
    await user.click(screen.getByRole("checkbox", { name: "Select run 4" }));
    await user.click(screen.getByRole("button", { name: /^Compare selected/ }));
    await screen.findByRole("heading", { name: /^Scenario comparison/ });
    await expectClean();
  });

  it("error banner and decision-trace error state", async () => {
    const b = new FakeBackend().install();
    const { user } = await renderWithHistory(b);
    b.on("GET", /\/decisions$/, { status: 500, json: { detail: "boom" } });
    await viewRun(user, 1);
    await screen.findAllByRole("alert");
    await expectClean();
  });
});

describe("accessibility: names, roles and semantics of the key controls", () => {
  it("every interactive control in a run view has an accessible name", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    await settled();
    const controls = [...document.querySelectorAll<HTMLElement>("button, select, input, textarea, [role=button], [role=slider], [tabindex]:not([tabindex='-1'])")];
    expect(controls.length).toBeGreaterThan(30);
    const unnamed = controls.filter((el) => !el.matches("[disabled]") && !((el as HTMLInputElement).labels?.length || el.getAttribute("aria-label") || el.textContent?.trim()));
    expect(unnamed.map((e) => e.outerHTML.slice(0, 100))).toEqual([]);
  });

  it("simulation controls use native semantics and descriptive names", async () => {
    new FakeBackend().install();
    const { user } = renderApp();
    await loadSample(user);
    for (const name of ["Engine", "Replenishment policy", "Failure signalling", "Supplier trust", "Select network"]) {
      expect(screen.getByRole("combobox", { name })).toBeInstanceOf(HTMLSelectElement);
    }
    expect(screen.getByRole("spinbutton", { name: "Horizon (days)" })).toHaveAttribute("type", "number");
    expect(screen.getByRole("spinbutton", { name: "Seed" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Name" })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Re-source around failed suppliers/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Run simulation/ })).toBeInstanceOf(HTMLButtonElement);
  });

  it("decision-trace filters, pagination and the day toggle are named native controls", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    await user.selectOptions(screen.getByRole("combobox", { name: "Trace agent" }), "LOGISTICS");
    await settled();
    const trace = within(screen.getByRole("heading", { name: "Agent decision trace" }).closest(".trace") as HTMLElement);
    expect(trace.getByRole("combobox", { name: "Trace agent" })).toBeInstanceOf(HTMLSelectElement);
    expect(trace.getByRole("combobox", { name: "Decision kind" })).toBeInstanceOf(HTMLSelectElement);
    expect(trace.getByRole("checkbox", { name: /^Only day \d+ \(follows the scrubber\)$/ })).toBeInstanceOf(HTMLInputElement);
    expect(trace.getByRole("button", { name: /^Load \d+ more$/ })).toBeInstanceOf(HTMLButtonElement);
  });

  it("the decision feed exposes its busy state and errors are announced as alerts", async () => {
    const b = new FakeBackend().install();
    const { user } = await renderWithHistory(b);
    b.on("GET", /\/decisions$/, { status: 500, json: { detail: "x" } });
    await viewRun(user, 1);
    expect(await screen.findByRole("alert", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(document.querySelector(".trace .feed")).toHaveAttribute("aria-busy", "false");
  });

  it("validation messages are exposed as status regions", async () => {
    new FakeBackend().install();
    const { user } = renderApp();
    await loadSample(user);
    fireEvent.change(screen.getByLabelText("Seed"), { target: { value: "1.5" } });
    expect(screen.getByRole("status")).toHaveTextContent("Seed must be a whole number");
  });

  it("network graph nodes are buttons with a state (aria-pressed) and a full textual description", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    const run = within(screen.getByRole("heading", { name: /^Run #1 / }).closest("section")!);
    const buttons = within(run.getByRole("group", { name: "Supply chain network" })).getAllByRole("button");
    expect(buttons).toHaveLength(fx.network.nodes.length);
    for (const b of buttons) {
      expect(b).toHaveAttribute("aria-pressed");
      expect(b).toHaveAttribute("tabindex", "0");
      expect(b.getAttribute("aria-labelledby")).toMatch(/-k .*-s$/);                      // name comes from the visible key + status text
      expect(b).toHaveAccessibleName(/^[A-Z]\d (inv \d+|DOWN|[a-z]{5})$/);
      expect(b).toHaveAccessibleDescription(/, (supplier|manufacturer|warehouse|distributor|retailer)/);
    }
  });
});

describe("accessibility: keyboard operation", () => {
  it("the whole scenario builder is reachable and operable with the keyboard", async () => {
    new FakeBackend().install();
    const { user } = renderApp();
    await loadSample(user);
    screen.getByRole("textbox", { name: "Name" }).focus();
    await user.tab();
    expect(screen.getByRole("spinbutton", { name: "Horizon (days)" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("spinbutton", { name: "Seed" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("checkbox", { name: /Re-source/ })).toHaveFocus();
    await user.keyboard(" ");
    expect(screen.getByRole("checkbox", { name: /Re-source/ })).not.toBeChecked();
    await user.tab();
    expect(screen.getByRole("combobox", { name: "Engine" })).toHaveFocus();
  });

  it("a disruption can be added with Enter on its button and removed again from the keyboard", async () => {
    new FakeBackend().install();
    const { user } = renderApp();
    await loadSample(user);
    screen.getByRole("button", { name: "+ Add disruption" }).focus();
    await user.keyboard("{Enter}");
    expect(screen.getAllByRole("combobox", { name: "Disruption type" })).toHaveLength(1);
    screen.getByRole("button", { name: "Remove disruption" }).focus();
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("combobox", { name: "Disruption type" })).not.toBeInTheDocument();
  });

  it("an agent is selectable on the graph and the trace updates, using only the keyboard", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    const run = within(screen.getByRole("heading", { name: /^Run #1 / }).closest("section")!);
    const graph = within(run.getByRole("group", { name: "Supply chain network" }));
    graph.getByRole("button", { name: /^S1 / }).focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(run.getByRole("combobox", { name: "Trace agent" })).toHaveValue("S1"));
    await user.tab();                                                       // next node in the tab order
    expect(graph.getByRole("button", { name: /^S2 / })).toHaveFocus();
    await user.keyboard(" ");
    await waitFor(() => expect(run.getByRole("combobox", { name: "Trace agent" })).toHaveValue("S2"));
  });

  it("the decision filters work from the keyboard", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    await settled();
    const trace = within(screen.getByRole("heading", { name: "Agent decision trace" }).closest(".trace") as HTMLElement);
    const day = trace.getByRole("checkbox", { name: /^Only day/ });
    day.focus();
    await user.keyboard(" ");
    expect(day).toBeChecked();
    await user.keyboard(" ");
    expect(day).not.toBeChecked();
  });

  it("Load more is a real button operable with Enter", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    await user.selectOptions(screen.getByRole("combobox", { name: "Trace agent" }), "LOGISTICS");
    await settled();
    const more = await screen.findByRole("button", { name: /^Load \d+ more$/ });
    more.focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("button", { name: /^Load \d+ more$/ })).not.toBeInTheDocument());
  });

  it("graph nodes are the only extra tab stops added by the SVG (no hidden or duplicate focusable elements)", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    const svgFocusables = [...document.querySelectorAll("svg [tabindex]")].filter((e) => e.getAttribute("tabindex") !== "-1");
    expect(svgFocusables).toHaveLength(fx.network.nodes.length);              // only the run graph's nodes; the overview is inert
  });
});

describe("accessibility: focus visibility", () => {
  const css = readFileSync(resolve(process.cwd(), "src/styles.css"), "utf-8");

  it("the stylesheet defines a visible focus indicator for buttons, inputs, selects and graph nodes", () => {
    expect(css).toMatch(/button:focus-visible[^{]*\{[^}]*outline:\s*3px/);
    expect(css).toMatch(/select:focus-visible/);
    expect(css).toMatch(/input:focus-visible/);
    expect(css).toMatch(/\.gnode:focus-visible/);
  });

  it("no rule removes the outline without a replacement", () => {
    const killers = [...css.matchAll(/([^{}]+)\{[^}]*outline:\s*(none|0)[^}]*\}/g)].map((m) => m[1].trim());
    expect(killers).toEqual([".gnode:focus"]);                               // replaced by .gnode:focus-visible rect stroke
    expect(css).toMatch(/\.gnode:focus-visible rect\s*\{[^}]*stroke/);
  });
});
