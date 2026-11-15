import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FakeBackend, gate, newBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";
import { loadSample, money, pct, renderApp } from "./test/utils";

const runBtn = () => screen.getByRole("button", { name: /run simulation|starting/i });
const builder = () => within(screen.getByRole("heading", { name: "Scenario builder" }).closest("section")!);
const addDisruption = async (user: ReturnType<typeof renderApp>["user"]) => user.click(builder().getByRole("button", { name: "+ Add disruption" }));
const typeInto = (label: string | RegExp, value: string) => fireEvent.change(builder().getByLabelText(label), { target: { value } });

describe("A. simulation workflow: creating a scenario", () => {
  it("starts empty and offers the sample network", async () => {
    newBackend();
    renderApp();
    expect(await screen.findByText("Load the sample network to begin.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Scenario builder" })).not.toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Select network" })).toHaveDisplayValue("No networks yet");
  });

  it("loading the sample network shows the network, its description and the scenario builder", async () => {
    const b = newBackend();
    const { user } = renderApp();
    await loadSample(user);
    expect(b.callsTo("POST", /from-template\/four_tier$/)).toHaveLength(1);
    expect(screen.getByRole("group", { name: "Supply chain network" })).toBeInTheDocument();
    expect(screen.getByText(fx.network.description)).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Select network" })).toHaveDisplayValue(`${fx.network.name} (#1)`);
    expect(runBtn()).toBeEnabled();
  });

  it("defaults to the agent engine and shows its policy controls", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    expect(screen.getByRole("combobox", { name: "Engine" })).toHaveDisplayValue(/Agent/);
    for (const name of ["Replenishment policy", "Failure signalling", "Supplier trust"]) expect(screen.getByRole("combobox", { name })).toBeInTheDocument();
    expect(screen.getByLabelText("Status update lag (days)")).toBeEnabled();
    expect(screen.getByLabelText(/Logistics may expedite/)).toBeChecked();
  });

  it("selecting the legacy engine hides agent-only controls and disruption ramp", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await addDisruption(user);
    expect(screen.getByLabelText("ramp (days)")).toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "Engine" }), "legacy");
    expect(screen.queryByRole("combobox", { name: "Failure signalling" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("ramp (days)")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("capacity lost (0–1)")).not.toBeInTheDocument();         // outage severity is agent-only
    await user.selectOptions(screen.getByRole("combobox", { name: "Engine" }), "agent");
    expect(screen.getByRole("combobox", { name: "Failure signalling" })).toBeInTheDocument();
  });

  it("silent signalling disables the status-lag control", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await user.selectOptions(screen.getByRole("combobox", { name: "Failure signalling" }), "silent");
    expect(screen.getByLabelText("Status update lag (days)")).toBeDisabled();
    await user.selectOptions(screen.getByRole("combobox", { name: "Failure signalling" }), "explicit");
    expect(screen.getByLabelText("Status update lag (days)")).toBeEnabled();
  });
});

describe("A. disruptions", () => {
  const targetOptions = () => within(builder().getByRole("combobox", { name: "Target node" })).getAllByRole("option").map((o) => o.textContent);

  it("a new disruption defaults to an outage of the first supplier", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await addDisruption(user);
    expect(builder().getByRole("combobox", { name: "Disruption type" })).toHaveValue("supplier_outage");
    expect(builder().getByRole("combobox", { name: "Target node" })).toHaveValue("S1");
    expect(targetOptions()).toEqual(["All suppliers", "S1 · PrimeParts Co", "S2 · BackupSource Ltd"]);
  });

  it.each([
    ["demand_spike", ["All retailers", "R1 · Store North-1", "R2 · Store North-2", "R3 · Store South-1", "R4 · Store South-2"]],
    ["transport_delay", ["All lanes", ...fx.network.nodes.map((n) => `${n.key} · ${n.name}`)]],
    ["capacity_loss", ["All nodes", ...fx.network.nodes.map((n) => `${n.key} · ${n.name}`)]],
  ])("offers only valid targets for %s and resets the target on type change", async (type, expected) => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await addDisruption(user);
    await user.selectOptions(builder().getByRole("combobox", { name: "Disruption type" }), type);
    expect(targetOptions()).toEqual(expected);
    expect(builder().getByRole("combobox", { name: "Target node" })).toHaveValue("");
  });

  it("changing the type applies that type's default magnitude", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await addDisruption(user);
    await user.selectOptions(builder().getByRole("combobox", { name: "Disruption type" }), "demand_spike");
    expect(builder().getByLabelText("× demand")).toHaveValue(2);
    await user.selectOptions(builder().getByRole("combobox", { name: "Disruption type" }), "capacity_loss");
    expect(builder().getByLabelText("fraction remaining (0–1)")).toHaveValue(0.4);
  });

  it("disruptions can be added several times and removed individually", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await addDisruption(user);
    await addDisruption(user);
    expect(builder().getAllByRole("combobox", { name: "Disruption type" })).toHaveLength(2);
    await user.selectOptions(builder().getAllByRole("combobox", { name: "Disruption type" })[1], "demand_spike");
    await user.click(builder().getAllByRole("button", { name: "Remove disruption" })[0]);
    const left = builder().getAllByRole("combobox", { name: "Disruption type" });
    expect(left).toHaveLength(1);
    expect(left[0]).toHaveValue("demand_spike");
  });
});

describe("A. validating invalid or incomplete configuration", () => {
  const msg = () => screen.queryByRole("status");

  it.each([
    ["an empty scenario name", () => typeInto("Name", ""), "Scenario name is required"],
    ["a zero horizon", () => typeInto("Horizon (days)", "0"), "Horizon must be a whole number from 1 to 1000"],
    ["a horizon above 1000", () => typeInto("Horizon (days)", "1001"), "Horizon must be a whole number from 1 to 1000"],
    ["a fractional horizon", () => typeInto("Horizon (days)", "10.5"), "Horizon must be a whole number from 1 to 1000"],
    ["a fractional seed", () => typeInto("Seed", "1.5"), "Seed must be a whole number"],
    ["a status lag of 0", () => typeInto("Status update lag (days)", "0"), "Status delay must be a whole number of days from 1 to 60"],
    ["a status lag above 60", () => typeInto("Status update lag (days)", "61"), "Status delay must be a whole number of days from 1 to 60"],
  ])("blocks %s", async (_n, act, text) => {
    const b = newBackend();
    const { user } = renderApp();
    await loadSample(user);
    act();
    expect(msg()).toHaveTextContent(text);
    expect(runBtn()).toBeDisabled();
    await user.click(runBtn());
    expect(b.callsTo("POST", /\/api\/scenarios$/)).toHaveLength(0);
  });

  it("recovers as soon as the field is corrected", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    typeInto("Horizon (days)", "0");
    expect(runBtn()).toBeDisabled();
    typeInto("Horizon (days)", "90");
    expect(msg()).not.toBeInTheDocument();
    expect(runBtn()).toBeEnabled();
  });

  it.each([
    ["starting after the horizon", (u: any) => { typeInto("Horizon (days)", "30"); typeInto("start day", "30"); return u; }, "Disruption 1: starts on day 30, after the horizon (30 days)"],
    ["a negative start", () => typeInto("start day", "-1"), "Disruption 1: start must be a whole number ≥ 0"],
    ["a zero duration", () => typeInto("days", "0"), "Disruption 1: duration must be ≥ 1 day"],
    ["an outage losing more than 100% of capacity", () => typeInto("capacity lost (0–1)", "1.5"), "Disruption 1: capacity fraction must be between 0 and 1"],
    ["a negative ramp", () => typeInto("ramp (days)", "-2"), "Disruption 1: ramp must be a whole number ≥ 0"],
  ])("blocks a disruption %s", async (_n, act, text) => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await addDisruption(user);
    act(user);
    expect(msg()).toHaveTextContent(text);
    expect(runBtn()).toBeDisabled();
  });

  it("blocks a capacity-loss fraction above 1 and a negative demand multiplier", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await addDisruption(user);
    await user.selectOptions(builder().getByRole("combobox", { name: "Disruption type" }), "capacity_loss");
    typeInto("fraction remaining (0–1)", "2");
    expect(msg()).toHaveTextContent("capacity fraction must be between 0 and 1");
    await user.selectOptions(builder().getByRole("combobox", { name: "Disruption type" }), "demand_spike");
    typeInto("× demand", "-1");
    expect(msg()).toHaveTextContent("magnitude must be ≥ 0");
  });

  it("the legacy engine does not require a valid status lag", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    typeInto("Status update lag (days)", "0");
    expect(runBtn()).toBeDisabled();
    await user.selectOptions(screen.getByRole("combobox", { name: "Engine" }), "legacy");
    expect(msg()).not.toBeInTheDocument();
    expect(runBtn()).toBeEnabled();
  });
});

describe("A. starting a simulation", () => {
  it("sends the configured agent scenario to the API exactly as the backend expects it", async () => {
    const b = newBackend();
    const { user } = renderApp();
    await loadSample(user);
    typeInto("Name", "Outage test");
    typeInto("Horizon (days)", "40");
    typeInto("Seed", "7");
    await user.selectOptions(screen.getByRole("combobox", { name: "Failure signalling" }), "silent");
    await user.selectOptions(screen.getByRole("combobox", { name: "Replenishment policy" }), "s_S");
    await user.selectOptions(screen.getByRole("combobox", { name: "Supplier trust" }), "advertised");
    await user.click(screen.getByLabelText(/Logistics may expedite/));
    await user.click(screen.getByLabelText(/Re-source around failed suppliers/));
    await addDisruption(user);
    typeInto("start day", "10");
    typeInto("days", "15");
    typeInto("capacity lost (0–1)", "0.5");
    typeInto("ramp (days)", "3");
    await user.click(runBtn());
    await screen.findByRole("heading", { name: /^Run #1 / });
    const [sc] = b.callsTo("POST", /\/api\/scenarios$/);
    expect(sc.body).toEqual({
      network_id: 1, name: "Outage test", horizon: 40, seed: 7,
      disruptions: [{ type: "supplier_outage", start: 10, duration: 15, target: "S1", magnitude: 0.5, ramp: 3 }],
      policy: { engine: "agent", rerouting: false, replenishment: "s_S", outage_signalling: "silent", status_delay: 2, learning: "advertised", expedite: false },
    });
    expect(b.callsTo("POST", /\/scenarios\/1\/jobs$/)).toHaveLength(1);                 // a background job is queued for the created scenario
    expect(b.callsTo("POST", /\/scenarios\/1\/run$/)).toHaveLength(0);                  // ... the page no longer blocks on a synchronous run
    expect(b.callsTo("POST", /\/scenarios\/1\/jobs$/)[0].headers?.["Idempotency-Key"]).toBeTruthy();
  });

  it("sends only engine and rerouting for the legacy engine", async () => {
    const b = newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await user.selectOptions(screen.getByRole("combobox", { name: "Engine" }), "legacy");
    await user.click(runBtn());
    await screen.findByRole("heading", { name: /^Run #1 / });
    expect(b.callsTo("POST", /\/api\/scenarios$/)[0].body.policy).toEqual({ engine: "legacy", rerouting: true });
  });

  it("shows results: KPIs, setup, run table row, agent panels and the graph", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await addDisruption(user);
    await user.click(runBtn());
    const title = await screen.findByRole("heading", { name: /^Run #1 — Scenario 1/ });
    const sec = within(title.closest("section")!);
    const m = fx.runs.outage.metrics;
    const kpi = (label: string) => sec.getByText(label, { selector: ".kl" }).closest(".kpi") as HTMLElement;
    expect(within(kpi("Fill rate")).getByText(pct(m.fill_rate))).toBeInTheDocument();
    expect(within(kpi("Operating cost")).getByText(money(m.costs.operating))).toBeInTheDocument();
    expect(within(kpi("Gross profit")).getByText(money(m.gross_profit!))).toBeInTheDocument();
    expect(within(kpi("Resilience")).getByText(m.resilience.score.toFixed(2))).toBeInTheDocument();
    expect(within(kpi("Detection lag")).getByText(`${m.information!.avg_detection_lag}d`)).toBeInTheDocument();
    expect(sec.getByText(/Disruptions:/).parentElement).toHaveTextContent("Supplier outage S1 · day 20–50");
    expect(sec.getByRole("heading", { name: "What the agents knew and when" })).toBeInTheDocument();
    expect(sec.getByRole("heading", { name: "Agent decision trace" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Runs" })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select run 1" })).toBeInTheDocument();
  });

  it("legacy results show no agent panels or decision trace", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await user.selectOptions(screen.getByRole("combobox", { name: "Engine" }), "legacy");
    await user.click(runBtn());
    await screen.findByRole("heading", { name: /^Run #1 / });
    expect(screen.queryByRole("heading", { name: "Agent decision trace" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "What the agents knew and when" })).not.toBeInTheDocument();
    const runView = within(screen.getByRole("heading", { name: /^Run #1 / }).closest("section")!);
    expect(runView.getByText(/legacy engine \(omniscient\)/)).toBeInTheDocument();
    expect(runView.queryByText("Gross profit")).not.toBeInTheDocument();            // profit/detection KPIs are agent-engine metrics
    expect(runView.queryByText("Detection lag")).not.toBeInTheDocument();
  });

  it("shows a busy state while the run is in flight and prevents a second submission", async () => {
    const g = gate<void>();
    const b = newBackend();
    b.on("POST", /\/scenarios\/\d+\/jobs$/, async (c) => { await g.promise; return b.route(c); });
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    await waitFor(() => expect(screen.getByRole("button", { name: "Starting…" })).toBeDisabled());
    g.resolve();
    await screen.findByRole("heading", { name: /^Run #1 / });
    expect(runBtn()).toHaveTextContent("▶ Run simulation");
    expect(b.callsTo("POST", /\/api\/scenarios$/)).toHaveLength(1);
  });

  it("the next scenario gets the next default name", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    await screen.findByRole("heading", { name: /^Run #1 / });
    expect(builder().getByLabelText("Name")).toHaveValue("Scenario 2");
  });
});

describe("F. failures while creating or running", () => {
  it("shows the backend's validation errors and stays usable", async () => {
    const b = newBackend();
    b.on("POST", /\/api\/scenarios$/, { status: 422, json: fx.scenario422 });
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(fx.scenario422.detail.errors[0]);
    expect(runBtn()).toBeEnabled();
    expect(screen.queryByRole("heading", { name: /^Run #/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Dismiss error" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("a failed run keeps the created scenario out of the results and reports the server error", async () => {
    const b = newBackend();
    b.on("POST", /\/scenarios\/\d+\/jobs$/, { status: 500, text: "Internal Server Error" });
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    expect(await screen.findByRole("alert")).toHaveTextContent(/Internal Server Error|HTTP 500/);
    expect(screen.queryByRole("heading", { name: "Runs" })).not.toBeInTheDocument();
    expect(runBtn()).toBeEnabled();
  });

  it("a successful run after a failure clears the error", async () => {
    const b = newBackend();
    let first = true;
    b.on("POST", /\/api\/scenarios$/, (c) => { if (first) { first = false; return { status: 422, json: fx.scenario422 }; } return b.route(c); });
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    await screen.findByRole("alert");
    await user.click(runBtn());
    await screen.findByRole("heading", { name: /^Run #/ });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("explains an unreachable backend when loading networks", async () => {
    const b = new FakeBackend().install();
    b.on("GET", /\/api\/networks$/, { networkError: "Failed to fetch" });
    renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load networks: Cannot reach the SupplyMind API/);
    expect(screen.getByRole("button", { name: /load sample network/i })).toBeInTheDocument();      // the page still renders
  });

  it("explains an unreachable backend when loading the sample network", async () => {
    const b = newBackend();
    b.on("POST", /from-template/, { networkError: "Failed to fetch" });
    const { user } = renderApp();
    await user.click(await screen.findByRole("button", { name: /load sample network/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Cannot reach the SupplyMind API/);
  });

  it.each([
    ["a non-list network response", { json: { not: "a list" } }, /unexpected response for \/networks/],
    ["an empty body", { text: "" }, /empty response/],
    ["invalid JSON", { text: "<!doctype html>" }, /not valid JSON/],
    ["an authorization error", { status: 401, json: { detail: "Not authenticated" } }, /Not authenticated/],
  ])("handles %s with a readable message instead of a blank page", async (_n, reply, text) => {
    newBackend().on("GET", /\/api\/networks$/, reply);
    renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.getByRole("heading", { name: "SupplyMind" })).toBeInTheDocument();
  });

  it("a job response without a status is reported, not rendered", async () => {
    const b = newBackend();
    b.on("POST", /\/scenarios\/\d+\/jobs$/, { status: 201, json: { id: 9, scenario_id: 1 } });
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    expect(await screen.findByRole("alert")).toHaveTextContent(/unexpected response for \/scenarios\/1\/jobs/);
    expect(screen.queryByRole("heading", { name: /^Run #/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Background jobs" })).not.toBeInTheDocument();
  });

  it("a finished job whose run response is missing its time series is reported, not rendered", async () => {
    const b = newBackend();
    b.on("GET", /\/api\/runs\/\d+$/, { status: 200, json: { id: 1, scenario_id: 1, metrics: fx.runs.baseline.metrics } });
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load the result of job #1.*unexpected response for \/runs\/1/);
    expect(screen.queryByRole("heading", { name: /^Run #/ })).not.toBeInTheDocument();
  });
});
