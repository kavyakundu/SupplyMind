import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import App from "./App";
import { FakeBackend, gate } from "./test/fakeBackend";
import { fx, IDS } from "./test/fixtures";
import { loadSample, money, pct, renderApp, renderWithHistory, runRow, viewRun } from "./test/utils";

const byId = (id: number) => [fx.runs.outage, fx.runs.baseline, fx.runs.legacy, fx.runs.other_seed, fx.runs.long].find((r) => r.id === id)!;
const sc = (id: number) => fx.scenarios.find((s) => s.id === id)!;
const cells = (tr: Element) => [...tr.querySelectorAll("td")].map((c) => c.textContent);
const compareBtn = () => screen.getByRole("button", { name: /^Compare selected/ });
const pick = async (user: ReturnType<typeof userEvent.setup>, ...ids: number[]) => { for (const id of ids) await user.click(screen.getByRole("checkbox", { name: `Select run ${id}` })); };

describe("E. saved runs", () => {
  it("lists every saved run of the network, newest first, with its scenario and results", async () => {
    await renderWithHistory(new FakeBackend().install());
    const ids = screen.getAllByRole("checkbox", { name: /^Select run / }).map((c) => c.getAttribute("aria-label"));
    expect(ids).toEqual(["Select run 5", "Select run 4", "Select run 3", "Select run 2", "Select run 1"]);
    const row = cells(runRow(IDS.outage));
    const r = byId(IDS.outage);
    expect(row[1]).toBe("#1");
    expect(row[2]).toBe("Agent outage");
    expect(row[4]).toBe(String(sc(1).seed));
    expect(row[5]).toBe(pct(r.metrics.fill_rate));
    expect(row[6]).toBe(String(r.metrics.lost_sales));
    expect(row[7]).toBe(money(r.metrics.costs.operating));
    expect(row[8]).toBe(r.metrics.resilience.score.toFixed(2));
  });

  it("shows each run's engine, disruptions and policy in the table", async () => {
    await renderWithHistory(new FakeBackend().install());
    expect(runRow(IDS.outage)).toHaveTextContent("Disruptions: Supplier outage S1 · day 10–25");
    expect(runRow(IDS.outage)).toHaveTextContent("agent engine · base_stock · failure signals: explicit (2d lag)");
    expect(runRow(IDS.baseline)).toHaveTextContent("Disruptions: none (baseline)");
    expect(runRow(IDS.legacy)).toHaveTextContent("legacy engine (omniscient)");
    expect(runRow(IDS.legacy)).not.toHaveTextContent("agent engine");
  });

  it("opens a previous run from the server and shows its own results and configuration", async () => {
    const b = new FakeBackend().install();
    const { user } = await renderWithHistory(b);
    expect(screen.queryByRole("heading", { name: /^Run #/ })).not.toBeInTheDocument();
    await viewRun(user, 2);
    expect(b.callsTo("GET", /\/api\/runs\/2$/)).toHaveLength(1);
    const sec = within(screen.getByRole("heading", { name: /^Run #2 / }).closest("section")!);
    expect(sec.getByRole("heading", { name: /^Run #2 — Agent baseline \(seed 7, 40 days/ })).toBeInTheDocument();
    expect(sec.getByText("Fill rate", { selector: ".kl" }).closest(".kpi")).toHaveTextContent(pct(byId(2).metrics.fill_rate));
    expect(sec.getByText(/Disruptions:/).parentElement).toHaveTextContent("none (baseline)");
  });

  it("an agent run offers the agent panels and decision trace; a legacy run does not", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 1);
    expect(screen.getByRole("heading", { name: "Agent decision trace" })).toBeInTheDocument();
    await viewRun(user, 3);
    expect(screen.queryByRole("heading", { name: "Agent decision trace" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "What the agents knew and when" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /^Run #3 — Legacy baseline/ })).toBeInTheDocument();
  });

  it("highlights the run being viewed", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await viewRun(user, 4);
    expect(runRow(4)).toHaveClass("sel");
    await viewRun(user, 2);
    expect(runRow(4)).not.toHaveClass("sel");
    expect(runRow(2)).toHaveClass("sel");
  });

  it("shows a loading note while a previous run is being fetched", async () => {
    const b = new FakeBackend().install();
    const g = gate<void>();
    const { user } = await renderWithHistory(b);
    b.on("GET", /\/api\/runs\/2$/, async (c) => { await g.promise; return b.route(c); });
    await user.click(within(runRow(2)).getByRole("button", { name: "View" }));
    expect(await screen.findByText("Loading run #2…")).toBeInTheDocument();
    g.resolve();
    await screen.findByRole("heading", { name: /^Run #2 / });
    expect(screen.queryByText("Loading run #2…")).not.toBeInTheDocument();
  });

  it("reports when a saved run can no longer be loaded", async () => {
    const b = new FakeBackend().install();
    const { user } = await renderWithHistory(b);
    b.on("GET", /\/api\/runs\/2$/, { status: 404, json: fx.notFound404 });
    await user.click(within(runRow(2)).getByRole("button", { name: "View" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load run: Run 99999 not found");
    expect(screen.queryByRole("heading", { name: /^Run #2 / })).not.toBeInTheDocument();
  });

  it("keeps separate history per network", async () => {
    const b = new FakeBackend().install();
    const { user } = await renderWithHistory(b);
    expect(screen.getAllByRole("checkbox", { name: /^Select run / })).toHaveLength(5);
    await user.click(screen.getByRole("button", { name: /load sample network/i }));          // creates network #2 (no history)
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Select network" })).toHaveDisplayValue(/\(#2\)/));
    expect(screen.queryByRole("heading", { name: "Runs" })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "Select network" }), "1");
    expect(await screen.findAllByRole("checkbox", { name: /^Select run / })).toHaveLength(5);
  });

  it("a new run is added to the top of the saved list", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await user.click(screen.getByRole("button", { name: /run simulation/i }));
    await screen.findByRole("heading", { name: /^Run #6 / });
    expect(screen.getAllByRole("checkbox", { name: /^Select run / })[0]).toHaveAccessibleName("Select run 6");
    expect(screen.getAllByRole("checkbox", { name: /^Select run / })).toHaveLength(6);
  });
});

describe("E. comparing runs", () => {
  it("needs at least two selected runs", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    expect(compareBtn()).toBeDisabled();
    await pick(user, 2);
    expect(compareBtn()).toBeDisabled();
    expect(compareBtn()).toHaveTextContent("Compare selected (1)");
    await pick(user, 1);
    expect(compareBtn()).toBeEnabled();
    expect(compareBtn()).toHaveTextContent("Compare selected (2)");
    await pick(user, 1);                                        // deselect
    expect(compareBtn()).toBeDisabled();
  });

  it("compares compatible runs in click order and shows disruptions, policy and metrics side by side", async () => {
    const b = new FakeBackend().install();
    const { user } = await renderWithHistory(b);
    await pick(user, 2, 1);
    await user.click(compareBtn());
    const h = await screen.findByRole("heading", { name: /^Scenario comparison/ });
    expect(b.callsTo("POST", /\/api\/compare$/)[0].body).toEqual({ run_ids: [2, 1] });
    const t = within(h.parentElement!.querySelector("table")!);
    expect(t.getAllByRole("columnheader").map((c) => c.textContent)).toEqual(["Metric", "#2 Agent baseline", "#1 Agent outage"]);
    const row = (label: string) => cells(t.getByText(label, { selector: "td" }).closest("tr")!);
    expect(row("Disruptions")).toEqual(["Disruptions", "none", "Supplier outage S1 · day 10–25"]);
    expect(row("Policy")[1]).toContain("agent engine · base_stock · failure signals: explicit (2d lag)");
    expect(row("Policy")[1]).toContain("seed 7");
    const [base, hit] = fx.compareOk.rows;
    expect(row("Fill rate")[1]).toBe(pct(base.metrics.fill_rate));
    expect(row("Gross profit (agent engine)")[1]).toBe(money(base.metrics.gross_profit));
    expect(row("Gross profit (agent engine)")[2]).toContain(money(hit.metrics.gross_profit));
    expect(row("Gross profit (agent engine)")[2]).toContain(`(${Math.round(hit.delta_vs_first.gross_profit).toLocaleString()})`);     // delta vs the first run
    expect(row("Fill rate")[2]).toContain("(0.0 pp)");
    expect(within(h.parentElement!).queryByRole("status")).not.toBeInTheDocument();           // compatible: no warning
  });

  it("warns, but still compares, when the seeds differ", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await pick(user, 1, 4);
    await user.click(compareBtn());
    const h = await screen.findByRole("heading", { name: /^Scenario comparison/ });
    expect(within(h.parentElement!).getByRole("status")).toHaveTextContent("⚠ runs use different seeds: differences include random demand/lateness noise, not just the scenario");
    expect(within(h.parentElement!).getAllByRole("columnheader").map((c) => c.textContent)).toContain("#4 Agent outage seed 8");
  });

  it("shows the backend's validation error for incompatible runs and no table", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await pick(user, 1, 5);                                       // 40-day vs 60-day horizons
    await user.click(compareBtn());
    expect(await screen.findByRole("alert")).toHaveTextContent(fx.compareHorizon422.detail.errors[0]);
    expect(screen.queryByRole("heading", { name: /^Scenario comparison/ })).not.toBeInTheDocument();
  });

  it("changing the selection discards a stale comparison", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await pick(user, 2, 1);
    await user.click(compareBtn());
    await screen.findByRole("heading", { name: /^Scenario comparison/ });
    await pick(user, 4);
    expect(screen.queryByRole("heading", { name: /^Scenario comparison/ })).not.toBeInTheDocument();
  });

  it("switching network clears the selection", async () => {
    const { user } = await renderWithHistory(new FakeBackend().install());
    await pick(user, 2, 1);
    await user.click(screen.getByRole("button", { name: /load sample network/i }));
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Select network" })).toHaveDisplayValue(/\(#2\)/));
    await user.selectOptions(screen.getByRole("combobox", { name: "Select network" }), "1");
    expect(await screen.findByRole("button", { name: "Compare selected (0)" })).toBeDisabled();
  });
});

describe("F. persistence and reloading", () => {
  it("a page reload restores the saved runs from the server and reopens them with identical results", async () => {
    const b = new FakeBackend().install();
    const first = await renderWithHistory(b);
    await viewRun(first.user, 1);
    const kpis = () => [...document.querySelectorAll(".kpi")].map((k) => k.textContent);
    const before = kpis();
    first.unmount();

    const user = userEvent.setup();
    render(<App />);                                              // a fresh app instance: no client state survives
    await screen.findByRole("heading", { name: "Runs" });
    expect(screen.getAllByRole("checkbox", { name: /^Select run / })).toHaveLength(5);
    expect(screen.queryByRole("heading", { name: /^Run #/ })).not.toBeInTheDocument();
    await viewRun(user, 1);
    expect(kpis()).toEqual(before);
    expect(b.callsTo("GET", /\/api\/runs\/1$/)).toHaveLength(2);       // fetched again, not cached across reloads
  });

  it("runs created in one session survive a reload", async () => {
    const b = new FakeBackend().install();
    const first = renderApp();
    await loadSample(first.user);
    await first.user.click(screen.getByRole("button", { name: /run simulation/i }));
    await screen.findByRole("heading", { name: /^Run #1 / });
    first.unmount();
    renderApp();
    expect(await screen.findByRole("checkbox", { name: "Select run 1" })).toBeInTheDocument();
    expect(b.networks).toHaveLength(1);
  });

  it("reports a failure loading the saved history but still lets the user start new runs", async () => {
    const b = new FakeBackend().install();
    b.withHistory();
    b.on("GET", /\/api\/runs$/, { status: 500, text: "boom" });
    renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load run history/);
    expect(screen.getByRole("button", { name: /run simulation/i })).toBeEnabled();
  });

  it("history containing runs of other networks does not leak into this network's list", async () => {
    const b = new FakeBackend().install();
    b.withHistory();
    b.runs.push({ ...structuredClone(fx.runs.baseline), id: 99, scenario_id: 4242 });          // belongs to no scenario of network 1
    renderApp();
    await screen.findByRole("heading", { name: "Runs" });
    expect(screen.queryByRole("checkbox", { name: "Select run 99" })).not.toBeInTheDocument();
  });
});
