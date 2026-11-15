/** PC-08: the Monte Carlo workflow in the simulate page, against the fake backend (real-contract fixtures). */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FakeBackend, gate, newBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";
import { loadSample, renderApp } from "./test/utils";

const card = () => within(screen.getByRole("region", { name: "Monte Carlo experiments" }));
const ready = () => screen.findByRole("region", { name: "Monte Carlo experiments" });
const submitBtn = () => card().getByRole("button", { name: /run experiment|submitting/i });
const pick = (label: string, value: string) => fireEvent.change(card().getByLabelText(label), { target: { value } });
const num = (label: string, value: string) => fireEvent.change(card().getByLabelText(label), { target: { value } });

/** Backend that already holds the sample network #1 (and so the fixture batches, which belong to it). */
function withBatches(b: FakeBackend, names: ("partial_failed" | "running" | "cancelled" | "paired_completed" | "monte_carlo_completed")[]) {
  b.withHistory();
  const trials: Record<string, "partial_trials" | "running_trials" | "paired_trials" | "monte_carlo_trials"> = { partial_failed: "partial_trials", running: "running_trials", paired_completed: "paired_trials",
    monte_carlo_completed: "monte_carlo_trials", cancelled: "partial_trials" };
  for (const n of names) {
    const batch = structuredClone(fx.batches[n]);
    b.batches.push(batch);
    b.batchTrials.set(batch.id, structuredClone(fx.batches[trials[n]]));
  }
  b.autoAdvance = false;
  return b;
}

describe("PC-08: configuring and submitting an experiment", () => {
  it("submits a paired experiment with explicit sequential seeds and an idempotency key, then shows queued, running and the statistics", async () => {
    const b = newBackend();
    b.autoAdvance = false;
    const { user } = renderApp();
    await loadSample(user);
    expect(card().getByLabelText("Experiment type")).toHaveValue("paired");
    num("Number of trials", "6"); num("First seed", "1");
    await user.click(submitBtn());
    expect(await card().findByRole("table", { name: "Monte Carlo batches" })).toBeInTheDocument();
    const post = b.callsTo("POST", /\/scenarios\/\d+\/batches$/)[0];
    expect(post.body).toEqual({ mode: "paired", trials: 6, seed_strategy: "sequential", confidence: 0.95, base_seed: 1, baseline: { disruptions: [], policy: {} } });
    expect(post.headers?.["Idempotency-Key"]).toBeTruthy();
    expect(b.callsTo("POST", /\/api\/scenarios$/)).toHaveLength(1);                       // the scenario of the form is created first
    expect(within(card().getByRole("table", { name: "Monte Carlo batches" })).getByText("Queued")).toBeInTheDocument();
    expect(card().getByRole("heading", { name: /^Batch #1/ })).toBeInTheDocument();
    expect(await card().findByText(/No trial has completed yet/)).toBeInTheDocument();
    expect(card().queryByRole("table", { name: "Paired differences" })).not.toBeInTheDocument();

    b.advanceBatch(1);
    await waitFor(() => expect(within(card().getByRole("table", { name: "Monte Carlo batches" })).getByText("Running")).toBeInTheDocument());
    expect(card().getByRole("progressbar", { name: "Batch 1 progress" })).toHaveAttribute("value", "3");
    expect(card().getAllByText(/3 of 6 trials/).length).toBeGreaterThan(0);

    b.advanceBatch(1);
    expect(await card().findByRole("table", { name: "Paired differences" })).toBeInTheDocument();
    expect(within(card().getByRole("table", { name: "Monte Carlo batches" })).getByText("Completed")).toBeInTheDocument();
    const r = fx.batches.paired_completed.results!;
    const fill = r.metrics.fill_rate;
    const treat = within(card().getByRole("table", { name: "Treatment summary" }));
    const trow = treat.getByText("Fill rate").closest("tr")! as HTMLTableRowElement;
    expect(trow.cells[2]).toHaveTextContent((fill.treatment.mean! * 100).toFixed(1) + "%");
    expect(trow.cells[1]).toHaveTextContent(String(fill.treatment.n));
    const paired = within(card().getByRole("table", { name: "Paired differences" }));
    const prow = paired.getByText("Fill rate").closest("tr")!;
    expect(prow).toHaveTextContent((fill.paired!.diff.mean! * 100).toFixed(1));
    expect(prow).toHaveTextContent(`${fill.paired!.better} better, ${fill.paired!.worse} worse, ${fill.paired!.ties} equal`);
    expect(card().getByRole("list", { name: "Notes on these results" })).toHaveTextContent(/very unreliable/);       // the sample-size warning is shown
    expect(card().getByText(/not proof that one configuration is better/)).toBeInTheDocument();
    expect(card().getByText(/Demand matching: 6 of 6 pairs have identical total demand/)).toBeInTheDocument();
    expect(card().getAllByRole("row").length).toBeGreaterThan(20);                          // statistics rows plus one row per trial
    expect(card().getByRole("table", { name: "Trials" })).toBeInTheDocument();
  });

  it("a Monte Carlo (single configuration) experiment sends no baseline and shows no paired table", async () => {
    const b = newBackend();
    const { user } = renderApp();
    await loadSample(user);
    pick("Experiment type", "monte_carlo");
    expect(card().queryByLabelText("Baseline simulator")).not.toBeInTheDocument();
    pick("Confidence level", "0.9");
    await user.click(submitBtn());
    expect(await card().findByRole("table", { name: "Treatment summary" }, { timeout: 4000 })).toBeInTheDocument();
    const body = b.callsTo("POST", /\/batches$/)[0].body;
    expect(body.mode).toBe("monte_carlo");
    expect(body.baseline).toBeUndefined();
    expect(body.confidence).toBe(0.9);
    expect(card().queryByRole("table", { name: "Paired differences" })).not.toBeInTheDocument();
  });

  it("strategy comparison: the baseline can keep the disruptions and change the engine or rerouting, with a disclosure for different engines", async () => {
    const b = newBackend();
    b.autoAdvance = false;
    const { user } = renderApp();
    await loadSample(user);
    await user.click(screen.getByRole("button", { name: "+ Add disruption" }));
    pick("Baseline disruptions", "same");
    pick("Baseline simulator", "legacy");
    expect(card().getByText(/compares their operating assumptions, not only decision quality/)).toBeInTheDocument();
    pick("Baseline rerouting", "off");
    await user.click(submitBtn());
    await card().findByRole("table", { name: "Monte Carlo batches" });
    const body = b.callsTo("POST", /\/batches$/)[0].body;
    expect(body.baseline.disruptions).toHaveLength(1);
    expect(body.baseline.disruptions[0]).toMatchObject({ type: "supplier_outage", target: "S1" });
    expect(body.baseline.policy).toEqual({ engine: "legacy", rerouting: false });
  });

  it("explicit seeds must match the number of trials and be distinct; the button explains why it is disabled", async () => {
    newBackend();
    const { user } = renderApp();
    await loadSample(user);
    num("Number of trials", "3");
    pick("Seed strategy", "explicit");
    expect(submitBtn()).toBeDisabled();
    expect(card().getByText(/Enter exactly 3 whole-number seeds/)).toBeInTheDocument();
    num("Seed list", "1, 2, 2");
    expect(card().getByText(/Seeds must all be different/)).toBeInTheDocument();
    num("Seed list", "4, 5, 6");
    expect(submitBtn()).toBeEnabled();
    num("Number of trials", "0");
    expect(card().getByText(/Trials must be a whole number from 1 to 500/)).toBeInTheDocument();
  });

  it("explicit seeds are sent as numbers", async () => {
    const b = newBackend();
    b.autoAdvance = false;
    const { user } = renderApp();
    await loadSample(user);
    num("Number of trials", "3");
    pick("Seed strategy", "explicit");
    num("Seed list", "7; 8 9");
    await user.click(submitBtn());
    await card().findByRole("table", { name: "Monte Carlo batches" });
    const body = b.callsTo("POST", /\/batches$/)[0].body;
    expect(body.seed_strategy).toBe("explicit");
    expect(body.seeds).toEqual([7, 8, 9]);
    expect(body.base_seed).toBeUndefined();
  });

  it("a rejected experiment shows the server's reason and queues nothing; the form stays usable", async () => {
    const b = newBackend();
    b.on("POST", /\/batches$/, { status: 422, json: { detail: { errors: ["the baseline and the treatment are identical: every difference would be exactly zero."] } } });
    const { user } = renderApp();
    await loadSample(user);
    await user.click(submitBtn());
    expect(await card().findByRole("alert")).toHaveTextContent("identical");
    expect(card().queryByRole("table", { name: "Monte Carlo batches" })).not.toBeInTheDocument();
    expect(submitBtn()).toBeEnabled();
  });

  it("a second click while the first submission is in flight submits nothing more", async () => {
    const b = newBackend();
    b.autoAdvance = false;
    const g = gate<void>();
    b.on("POST", /\/api\/scenarios$/, async (c) => { await g.promise; return b.route(c); });
    const { user } = renderApp();
    await loadSample(user);
    const btn = submitBtn();
    await user.click(btn);
    fireEvent.click(btn);
    g.resolve();
    await card().findByRole("table", { name: "Monte Carlo batches" });
    expect(b.callsTo("POST", /\/batches$/)).toHaveLength(1);
  });
});

describe("PC-08: partial failure, retry, cancellation and returning to the page", () => {
  it("a batch with a failed trial shows partial results, the reason, and retries only the failed trials", async () => {
    const b = withBatches(new FakeBackend().install(), ["partial_failed"]);
    const id = fx.batches.partial_failed.id;
    const { user } = renderApp();
    await ready();
    await user.click(await card().findByRole("button", { name: `View batch ${id}` }));
    expect(await card().findByText(/1 of 4 trials failed/)).toBeInTheDocument();
    expect(within(card().getByRole("table", { name: "Monte Carlo batches" })).getByText("Failed")).toBeInTheDocument();
    expect(card().getByText(/PARTIAL RESULT: 3 of 4 trials completed/)).toBeInTheDocument();
    expect(card().getByText(/the server stopped while this trial was running/)).toBeInTheDocument();       // the trial's own error
    const trials = within(card().getByRole("table", { name: "Trials" }));
    expect(trials.getAllByRole("row")).toHaveLength(5);
    await user.click(card().getByRole("button", { name: `Retry failed trials of batch ${id}` }));
    expect(b.callsTo("POST", new RegExp(`/batches/${id}/retry-failed$`))).toHaveLength(1);
    await waitFor(() => expect(card().queryByText(/1 of 4 trials failed/)).not.toBeInTheDocument());
    expect(card().queryByRole("button", { name: `Retry failed trials of batch ${id}` })).not.toBeInTheDocument();
    expect(card().getAllByText("Running").length).toBeGreaterThan(0);
  });

  it("a queued batch can be cancelled and shows its cancelled trials", async () => {
    const b = newBackend();
    b.autoAdvance = false;
    const { user } = renderApp();
    await loadSample(user);
    await user.click(submitBtn());
    await user.click(await card().findByRole("button", { name: "Cancel batch 1" }));
    await waitFor(() => expect(card().getAllByText("Cancelled", { selector: ".badge" }).length).toBeGreaterThan(0));
    expect(card().queryByRole("button", { name: "Cancel batch 1" })).not.toBeInTheDocument();
    expect(b.callsTo("POST", /\/batches\/1\/cancel$/)).toHaveLength(1);
    expect(card().getAllByText(/cancelled before it started/).length).toBeGreaterThan(0);
  });

  it("a failing cancel request is reported", async () => {
    const b = withBatches(new FakeBackend().install(), ["running"]);
    b.on("POST", /\/cancel$/, { status: 409, json: { detail: { errors: ["batch 7 is already completed"] } } });
    const { user } = renderApp();
    await ready();
    await user.click(await card().findByRole("button", { name: `Cancel batch ${fx.batches.running.id}` }));
    expect(await card().findByRole("alert")).toHaveTextContent("already completed");
  });

  it("a running batch is still shown after a reload and its results arrive when it finishes", async () => {
    const b = new FakeBackend().install();
    b.autoAdvance = false;
    const first = renderApp();
    await loadSample(first.user);
    await first.user.click(submitBtn());
    await card().findByRole("table", { name: "Monte Carlo batches" });
    b.advanceBatch(1);
    first.unmount();
    renderApp();                                                                        // nothing in memory
    await ready();
    expect(await card().findByRole("table", { name: "Monte Carlo batches" })).toBeInTheDocument();
    expect(within(card().getByRole("table", { name: "Monte Carlo batches" })).getByText("Running")).toBeInTheDocument();
    await userEventClick("View batch 1");
    b.advanceBatch(1);
    expect(await card().findByRole("table", { name: "Paired differences" })).toBeInTheDocument();
  });

  it("a trial can be re-run as an ordinary job, which then appears under Background jobs", async () => {
    const b = withBatches(new FakeBackend().install(), ["paired_completed"]);
    b.batches[0].scenario_id = 1;
    const id = fx.batches.paired_completed.id;
    const { user } = renderApp();
    await ready();
    await user.click(await card().findByRole("button", { name: `View batch ${id}` }));
    await user.click(await card().findByRole("button", { name: "Re-run as job, trial 2" }));
    expect(b.callsTo("POST", new RegExp(`/batches/${id}/trials/2/jobs$`))).toHaveLength(1);
    expect(b.callsTo("POST", /trials\/2\/jobs/)[0].query.get("arm")).toBe("treatment");
    expect(await screen.findByRole("region", { name: "Background jobs" })).toBeInTheDocument();
    await user.click(card().getByRole("button", { name: "Baseline as job, trial 3" }));
    expect(b.callsTo("POST", /trials\/3\/jobs/)[0].query.get("arm")).toBe("baseline");
  });

  it("a status-refresh failure is shown and does not hide the batches", async () => {
    const b = withBatches(new FakeBackend().install(), ["running"]);
    let n = 0;
    b.on("GET", /\/api\/batches$/, (c) => (++n >= 2 && n <= 4 ? { status: 503, text: "unavailable" } : b.route(c)));
    renderApp();
    await ready();
    expect(await card().findByText(/Could not refresh Monte Carlo status/)).toBeInTheDocument();
    expect(card().getByRole("table", { name: "Monte Carlo batches" })).toBeInTheDocument();
    await waitFor(() => expect(card().queryByText(/Could not refresh Monte Carlo status/)).not.toBeInTheDocument());
  });

  it("failing to load the batch list does not break the page", async () => {
    const b = new FakeBackend().install();
    b.withHistory();
    b.on("GET", /\/api\/batches$/, { status: 500, text: "boom" });
    renderApp();
    await ready();
    expect(await card().findByText(/Could not refresh Monte Carlo status/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /run simulation/i })).toBeEnabled();
    expect(submitBtn()).toBeEnabled();
  });

  it("a Monte Carlo batch of another network is not listed", async () => {
    const b = withBatches(new FakeBackend().install(), ["running"]);
    b.batches[0].network_id = 99;
    renderApp();
    await ready();
    await screen.findByRole("heading", { name: "Runs" });
    expect(card().queryByRole("table", { name: "Monte Carlo batches" })).not.toBeInTheDocument();
  });
});

async function userEventClick(name: string) {
  const { default: userEvent } = await import("@testing-library/user-event");
  await userEvent.setup().click(card().getByRole("button", { name }));
}
