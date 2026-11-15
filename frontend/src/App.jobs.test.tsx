/** PC-07: background jobs in the simulate page. The fake backend moves jobs along (queued -> running -> completed) when the page polls. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FakeBackend, gate, newBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";
import { loadSample, renderApp } from "./test/utils";

const runBtn = () => screen.getByRole("button", { name: /run simulation|starting/i });
const jobs = () => within(screen.getByRole("region", { name: "Background jobs" }));
const row = (id: number) => jobs().getByText(`#${id}`).closest("tr")!;

/** Backend with the sample network, scenario 1 and the job fixtures of every status already stored (as after earlier use). */
function withJobs(b: FakeBackend, which: (keyof typeof fx.jobs)[]) {
  b.withHistory();
  for (const k of which) {
    const j = structuredClone(fx.jobs[k]);
    j.id = b.jobs.length + 1; j.network_id = 1; j.scenario_id = 1; j.run_id = j.run_id == null ? null : 2;
    b.jobs.push(j);
  }
  return b;
}

describe("PC-07: submitting a simulation", () => {
  it("queues a job and shows it going through queued, running and completed, then opens the run", async () => {
    const b = newBackend();
    b.autoAdvance = false;
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    expect(await screen.findByRole("region", { name: "Background jobs" })).toBeInTheDocument();
    expect(within(row(1)).getByText("Queued")).toBeInTheDocument();
    expect(runBtn()).toBeEnabled();                                                   // the page is not blocked while the job waits
    expect(screen.queryByRole("heading", { name: /^Run #/ })).not.toBeInTheDocument();

    b.advance(1);                                                                     // the worker picks it up
    await waitFor(() => expect(within(row(1)).getByText("Running")).toBeInTheDocument());
    const bar = within(row(1)).getByRole("progressbar", { name: "Job 1 progress" });
    expect(bar).toHaveAttribute("value", String(Math.floor(b.jobs[0].horizon! / 2)));
    expect(within(row(1)).getByText(new RegExp(`day ${Math.floor(b.jobs[0].horizon! / 2)} of ${b.jobs[0].horizon}`))).toBeInTheDocument();

    b.advance(1);                                                                     // it finishes
    await screen.findByRole("heading", { name: /^Run #1 / });
    expect(within(row(1)).getByText("Completed")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select run 1" })).toBeInTheDocument();      // listed in the normal run history
  });

  it("stops polling when no job is unfinished", async () => {
    const b = newBackend();
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    await screen.findByRole("heading", { name: /^Run #1 / });
    const n = b.callsTo("GET", /\/api\/jobs$/).length;
    await new Promise((r) => setTimeout(r, 120));
    expect(b.callsTo("GET", /\/api\/jobs$/).length).toBe(n);
  });

  it("a second click while the first submission is still in flight queues nothing more", async () => {
    const b = newBackend();
    b.autoAdvance = false;
    const g = gate<void>();
    b.on("POST", /\/api\/scenarios$/, async (c) => { await g.promise; return b.route(c); });
    const { user } = renderApp();
    await loadSample(user);
    const btn = runBtn();
    await user.click(btn);
    fireEvent.click(btn);                                                              // lands before React disables the button
    g.resolve();
    await screen.findByRole("region", { name: "Background jobs" });
    expect(b.callsTo("POST", /\/api\/scenarios$/)).toHaveLength(1);
    expect(b.jobs).toHaveLength(1);
    expect(b.callsTo("POST", /\/jobs$/)[0].headers?.["Idempotency-Key"]).toBeTruthy();
  });

  it("a rejected submission shows the server's message and queues nothing", async () => {
    const b = newBackend();
    b.on("POST", /\/scenarios\/\d+\/jobs$/, { status: 422, json: { detail: { errors: ["this run is too large even for a background job: 9 lanes"] } } });
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    expect(await screen.findByRole("alert")).toHaveTextContent("too large even for a background job");
    expect(screen.queryByRole("region", { name: "Background jobs" })).not.toBeInTheDocument();
    expect(runBtn()).toBeEnabled();
  });

  it("several jobs can wait at once", async () => {
    const b = newBackend();
    b.autoAdvance = false;
    const { user } = renderApp();
    await loadSample(user);
    await user.click(runBtn());
    await screen.findByRole("region", { name: "Background jobs" });
    await user.click(runBtn());
    await waitFor(() => expect(jobs().getAllByText("Queued")).toHaveLength(2));
  });
});

describe("PC-07: leaving the page and coming back", () => {
  it("an unfinished job is still shown after a reload and its run appears when it finishes", async () => {
    const b = new FakeBackend().install();
    b.autoAdvance = false;
    const first = renderApp();
    await loadSample(first.user);
    await first.user.click(runBtn());
    await screen.findByRole("region", { name: "Background jobs" });
    b.advance(1);                                                                     // running when the user leaves
    first.unmount();

    renderApp();                                                                      // a fresh page: nothing in memory
    expect(await screen.findByRole("region", { name: "Background jobs" })).toBeInTheDocument();
    await waitFor(() => expect(within(row(1)).getByText("Running")).toBeInTheDocument());
    expect(screen.queryByRole("checkbox", { name: "Select run 1" })).not.toBeInTheDocument();
    b.advance(1);
    expect(await screen.findByRole("checkbox", { name: "Select run 1" })).toBeInTheDocument();
    await waitFor(() => expect(within(row(1)).getByText("Completed")).toBeInTheDocument());
    expect(screen.queryByRole("heading", { name: /^Run #/ })).not.toBeInTheDocument();         // not opened: this page did not submit it
    await userOpen(1);
  });

  it("a completed job offers its run, which opens like any run", async () => {
    const b = withJobs(new FakeBackend().install(), ["completed"]);
    b.autoAdvance = false;
    renderApp();
    expect(await screen.findByRole("region", { name: "Background jobs" })).toBeInTheDocument();
    await userOpen(2);
  });

  it("job state of another network is not shown", async () => {
    const b = withJobs(new FakeBackend().install(), ["running"]);
    b.jobs[0].network_id = 99;
    b.autoAdvance = false;
    renderApp();
    await screen.findByRole("heading", { name: "Runs" });
    expect(screen.queryByRole("region", { name: "Background jobs" })).not.toBeInTheDocument();
  });
});

async function userOpen(runId: number) {
  const { default: userEvent } = await import("@testing-library/user-event");
  await userEvent.setup().click(jobs().getByRole("button", { name: `Open run #${runId}` }));
  await screen.findByRole("heading", { name: new RegExp(`^Run #${runId} `) });
}

describe("PC-07: failures, cancelling and retrying", () => {
  it("a failed job explains what happened and can be retried", async () => {
    const b = withJobs(new FakeBackend().install(), ["failed"]);
    b.autoAdvance = false;
    const { user } = renderApp();
    expect(await screen.findByText(/Job #1 failed: the server stopped while this job was running; retry it/)).toBeInTheDocument();
    expect(within(row(1)).getByText("Failed")).toBeInTheDocument();
    await user.click(jobs().getByRole("button", { name: "Retry job 1" }));
    await waitFor(() => expect(within(row(2)).getByText("Queued")).toBeInTheDocument());
    expect(within(row(2)).getByText(/retry of #1/)).toBeInTheDocument();
    expect(within(row(1)).getByText("Failed")).toBeInTheDocument();                  // the failure stays on record
    expect(b.callsTo("POST", /\/jobs\/1\/retry$/)).toHaveLength(1);
  });

  it("a queued job can be cancelled", async () => {
    const b = withJobs(new FakeBackend().install(), ["queued"]);
    b.autoAdvance = false;
    const { user } = renderApp();
    await user.click(await screen.findByRole("button", { name: "Cancel job 1" }));
    await waitFor(() => expect(within(row(1)).getByText("Cancelled")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Cancel job 1" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry job 1" })).toBeInTheDocument();
  });

  it("cancelling a running job shows 'cancelling' until the worker stops it", async () => {
    const b = withJobs(new FakeBackend().install(), ["running"]);
    b.autoAdvance = false;
    const { user } = renderApp();
    await user.click(await screen.findByRole("button", { name: "Cancel job 1" }));
    expect(await screen.findByText(/cancelling…/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel job 1" })).toBeDisabled();
    b.advance(1);
    await waitFor(() => expect(within(row(1)).getByText("Cancelled")).toBeInTheDocument());
  });

  it("a failing cancel request is reported", async () => {
    const b = withJobs(new FakeBackend().install(), ["queued"]);
    b.autoAdvance = false;
    b.on("POST", /\/jobs\/1\/cancel$/, { status: 409, json: { detail: { errors: ["job 1 is already completed"] } } });
    const { user } = renderApp();
    await user.click(await screen.findByRole("button", { name: "Cancel job 1" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("job 1 is already completed");
  });

  it("a polling failure is shown, polling continues, and the message goes away on recovery", async () => {
    const b = withJobs(new FakeBackend().install(), ["running"]);
    b.autoAdvance = false;
    let calls = 0;
    b.on("GET", /\/api\/jobs$/, (c) => (++calls >= 2 && calls <= 4 ? { status: 503, text: "unavailable" } : b.route(c)));
    renderApp();
    expect(await screen.findByText(/Could not refresh job status/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/Could not refresh job status/)).not.toBeInTheDocument());
    expect(within(row(1)).getByText("Running")).toBeInTheDocument();                 // the job itself was never marked failed
  });

  it("the jobs list failing to load does not break the page", async () => {
    const b = new FakeBackend().install();
    b.withHistory();
    b.on("GET", /\/api\/jobs$/, { status: 500, text: "boom" });
    renderApp();
    expect(await screen.findByRole("heading", { name: "Runs" })).toBeInTheDocument();
    expect(runBtn()).toBeEnabled();
  });
});
