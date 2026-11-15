import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { DecisionTrace } from "./App";
import { FakeBackend, gate } from "./test/fakeBackend";
import { fx } from "./test/fixtures";

const RUN = 1;
const M1 = fx.decisions.M1, S1 = fx.decisions.S1, LOG = fx.decisions.LOGISTICS, R1 = fx.decisions.R1;
const daysWith = (xs: { day: number }[]) => [...new Set(xs.map((d) => d.day))].sort((a, b) => a - b);
const ACTIVE_R1_DAY = daysWith(R1)[1];                                   // a day on which R1 certainly decided something
const QUIET_S1_DAY = Array.from({ length: 40 }, (_, i) => i).find((d) => !S1.some((x) => x.day === d))!;   // and one where S1 did not
const countKinds = (xs: { kind: string }[]) => xs.reduce<Record<string, number>>((a, d) => ({ ...a, [d.kind]: (a[d.kind] ?? 0) + 1 }), {});

/** Stateful host so the component sees realistic prop updates (graph selection, day scrubber). */
function Host({ initialSelected = null, initialDay = 0, onSelect }: { initialSelected?: string | null; initialDay?: number; onSelect?: (k: string | null) => void }) {
  const [selected, setSelected] = useState<string | null>(initialSelected);
  const [day, setDay] = useState(initialDay);
  return (
    <>
      {/* stand-ins for the graph and the day scrubber that live in RunView */}
      <button onClick={() => setSelected("R1")}>graph: click R1</button>
      <button onClick={() => setSelected("S1")}>graph: click S1</button>
      <button onClick={() => setSelected(null)}>graph: clear</button>
      <input type="range" aria-label="Simulation day" min={0} max={39} value={day} onChange={(e) => setDay(Number(e.target.value))} />
      <DecisionTrace runId={RUN} m={fx.runs.outage.metrics} net={fx.network} selected={selected}
        onSelect={(k) => { setSelected(k); onSelect?.(k); }} day={day} />
    </>
  );
}

const setup = (b: FakeBackend, props: Parameters<typeof Host>[0] = {}) => {
  b.install();
  return { user: userEvent.setup(), onSelect: props.onSelect, ...render(<Host {...props} />) };
};
const backend = () => new FakeBackend().withHistory();
const panel = () => within(screen.getByRole("heading", { name: "Agent decision trace" }).closest(".trace") as HTMLElement);
const rows = () => [...document.querySelectorAll<HTMLElement>(".trace .dec")].map((r) => ({
  day: r.querySelector(".d")!.textContent!, kind: r.querySelector(".t")!.textContent!, reason: r.querySelector(".r")!.textContent!,
}));
const agentSel = () => panel().getByRole("combobox", { name: "Trace agent" });
const kindSel = () => panel().getByRole("combobox", { name: "Decision kind" });
const footer = () => panel().getByText(/^Showing /);
const loaded = async () => { await waitFor(() => expect(document.querySelector(".trace .feed")).toHaveAttribute("aria-busy", "false")); };
const decisionCalls = (b: FakeBackend) => b.callsTo("GET", /\/decisions$/).map((c) => Object.fromEntries(c.query));

describe("D. decision trace: rendering", () => {
  it("renders the panel and defaults to the manufacturer M1 when nothing is selected", async () => {
    const b = backend();
    setup(b);
    expect(screen.getByRole("heading", { name: "Agent decision trace" })).toBeInTheDocument();
    await loaded();
    expect(agentSel()).toHaveValue("M1");
    expect(rows()).toHaveLength(M1.length);
    expect(footer()).toHaveTextContent(`Showing ${M1.length} of ${M1.length}`);
    expect(decisionCalls(b)[0]).toEqual({ limit: "200", agent: "M1" });
  });

  it("shows the correct reasoning, day and kind for each decision", async () => {
    setup(backend(), { initialSelected: "R1" });
    await loaded();
    const first = R1[0];                      // real decision from the engine: day 0 order with its base-stock reasoning
    expect(rows()[0]).toEqual({ day: `d${first.day}`, kind: first.kind, reason: first.reason });
    expect(rows()[0].reason).toMatch(/base-stock: position \d+ < target \d+/);
    expect(rows().map((r) => r.reason)).toEqual(R1.map((d) => d.reason));      // same text, same order (chronological)
    expect(rows().map((r) => Number(r.day.slice(1)))).toEqual([...rows()].map((r) => Number(r.day.slice(1))).sort((a, b) => a - b));
  });

  it("lists every node and the carrier as selectable agents", async () => {
    setup(backend());
    await loaded();
    const options = within(agentSel()).getAllByRole("option").map((o) => o.getAttribute("value"));
    expect(options).toEqual([...fx.network.nodes.map((n) => n.key), "LOGISTICS"]);
    expect(within(agentSel()).getByRole("option", { name: "LOGISTICS · carrier" })).toBeInTheDocument();
  });

  it("shows the selected agent's name and type in the selector", async () => {
    setup(backend(), { initialSelected: "S1" });
    await loaded();
    expect(within(agentSel()).getByRole("option", { name: "S1 · PrimeParts Co (supplier)" })).toBeInTheDocument();
  });

  it("states what a buyer currently believes about its suppliers, and nothing for non-buyers", async () => {
    setup(backend());
    await loaded();
    expect(panel().getByText(/^M1 believes:/)).toHaveTextContent(/S1 reliability .*S2 reliability/);
    const { user } = { user: userEvent.setup() };
    await user.selectOptions(agentSel(), "S1");
    await loaded();
    expect(panel().queryByText(/believes:/)).not.toBeInTheDocument();       // suppliers hold no beliefs about suppliers
  });
});

describe("D. decision trace: choosing an agent", () => {
  it("selecting an agent replaces the trace and reports the selection upward", async () => {
    const onSelect = vi.fn();
    const { user } = setup(backend(), { onSelect });
    await loaded();
    await user.selectOptions(agentSel(), "S1");
    await waitFor(() => expect(rows().map((r) => r.reason)).toEqual(S1.map((d) => d.reason)));
    expect(onSelect).toHaveBeenLastCalledWith("S1");
    expect(footer()).toHaveTextContent(`Showing ${S1.length} of ${S1.length}`);
    expect(rows().some((r) => r.kind === "went_down" && r.day === "d10" && r.reason === "plant unavailable")).toBe(true);
  });

  it("never shows stale decisions from the previously selected agent", async () => {
    const { user } = setup(backend());
    await loaded();
    const m1Only = M1.find((d) => d.kind === "produce")!.reason;      // only the manufacturer produces
    expect(rows().some((r) => r.reason === m1Only)).toBe(true);
    await user.selectOptions(agentSel(), "R2");
    await loaded();
    expect(rows().some((r) => r.reason === m1Only)).toBe(false);
    expect(rows().map((r) => r.kind)).not.toContain("produce");
    expect(rows().length).toBe(fx.decisions.R2.length);
  });

  it("ignores a slow response for a previous agent that arrives after the newer selection", async () => {
    const b = backend();
    const slow = gate<void>();
    b.on("GET", /\/decisions$/, async (c) => {
      if (c.query.get("agent") === "S1") await slow.promise;
      return { json: b.decisions(c.query) };
    });
    const { user } = setup(b);
    await loaded();
    await user.selectOptions(agentSel(), "S1");           // request stays pending
    await user.selectOptions(agentSel(), "D1");           // newer selection answers immediately
    await waitFor(() => expect(rows().length).toBe(fx.decisions.D1.length));
    await act(async () => { slow.resolve(); await Promise.resolve(); });      // the stale S1 reply finally arrives
    expect(agentSel()).toHaveValue("D1");
    expect(rows().length).toBe(fx.decisions.D1.length);
    expect(rows().some((r) => r.reason === "plant unavailable")).toBe(false);
    expect(footer()).toHaveTextContent(`of ${fx.decisions.D1.length}`);
  });

  it("selecting a node in the graph switches the trace to that agent and resets the kind filter", async () => {
    const { user } = setup(backend());
    await loaded();
    await user.selectOptions(kindSel(), "detected_outage");
    await loaded();
    expect(kindSel()).toHaveValue("detected_outage");
    await user.click(screen.getByRole("button", { name: "graph: click R1" }));
    await loaded();
    expect(agentSel()).toHaveValue("R1");
    expect(kindSel()).toHaveValue("");
    expect(rows().length).toBe(R1.length);
    await user.click(screen.getByRole("button", { name: "graph: click S1" }));            // a different node
    await loaded();
    expect(agentSel()).toHaveValue("S1");
    expect(rows().length).toBe(S1.length);
  });

  it("clearing the graph selection keeps the current agent", async () => {
    const { user } = setup(backend(), { initialSelected: "R1" });
    await loaded();
    await user.click(screen.getByRole("button", { name: "graph: clear" }));
    expect(agentSel()).toHaveValue("R1");
  });

  it("selecting the carrier clears the graph selection (it is not a graph node)", async () => {
    const onSelect = vi.fn();
    const { user } = setup(backend(), { onSelect, initialSelected: "M1" });
    await loaded();
    await user.selectOptions(agentSel(), "LOGISTICS");
    expect(onSelect).toHaveBeenLastCalledWith(null);
    await loaded();
    expect(footer()).toHaveTextContent(`of ${LOG.length}`);
  });
});

describe("D. decision trace: filtering by decision kind", () => {
  it("offers the agent's decision kinds with whole-history counts, most frequent first", async () => {
    setup(backend());
    await loaded();
    const kinds = countKinds(M1);
    const labels = within(kindSel()).getAllByRole("option").map((o) => o.textContent);
    expect(labels[0]).toBe(`All decisions (${M1.length})`);
    const expected = Object.entries(kinds).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${k} (${n})`);
    expect(labels.slice(1)).toEqual(expected);
  });

  it("filtering shows only that kind, with the matching total, and sends the filter to the API", async () => {
    const b = backend();
    const { user } = setup(b);
    await loaded();
    await user.selectOptions(kindSel(), "detected_outage");
    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(rows().every((r) => r.kind === "detected_outage")).toBe(true);
    expect(rows().map((r) => r.reason)).toEqual(M1.filter((d) => d.kind === "detected_outage").map((d) => d.reason));
    expect(footer()).toHaveTextContent("Showing 2 of 2");
    expect(decisionCalls(b).at(-1)).toEqual({ limit: "200", agent: "M1", kind: "detected_outage" });
  });

  it("counts in the selector keep describing the whole history while a filter is active", async () => {
    const { user } = setup(backend());
    await loaded();
    const before = within(kindSel()).getAllByRole("option").map((o) => o.textContent);
    await user.selectOptions(kindSel(), "detected_outage");
    await loaded();
    expect(within(kindSel()).getAllByRole("option").map((o) => o.textContent)).toEqual(before);
  });

  it("returning to 'All decisions' restores the full list", async () => {
    const { user } = setup(backend());
    await loaded();
    await user.selectOptions(kindSel(), "ship");
    await loaded();
    await user.selectOptions(kindSel(), "");
    await waitFor(() => expect(rows()).toHaveLength(M1.length));
  });

  it("changing agent resets the kind filter so a kind the new agent lacks cannot empty the view", async () => {
    const { user } = setup(backend());
    await loaded();
    await user.selectOptions(kindSel(), "produce");
    await loaded();
    await user.selectOptions(agentSel(), "R1");
    await loaded();
    expect(kindSel()).toHaveValue("");
    expect(rows().length).toBe(R1.length);
  });
});

describe("D. decision trace: switching to the carrier", () => {
  it("resets the kind filter when the carrier (which is not a graph node) is selected", async () => {
    const { user } = setup(backend());
    await loaded();
    await user.selectOptions(kindSel(), "produce");                  // a kind only the manufacturer has
    await loaded();
    await user.selectOptions(agentSel(), "LOGISTICS");
    await loaded();
    expect(kindSel()).toHaveValue("");
    expect(rows()).toHaveLength(200);
    expect(panel().queryByText("No decisions match this filter.")).not.toBeInTheDocument();
  });
});

describe("D. decision trace: following the simulation day", () => {
  const dayLabel = (n: number) => `Only day ${n} (follows the scrubber)`;

  it("is off by default and labelled with the current day", async () => {
    setup(backend(), { initialDay: 5 });
    await loaded();
    expect(panel().getByLabelText(dayLabel(5))).not.toBeChecked();
    expect(rows().length).toBe(M1.length);
  });

  it("enabling it shows only that day's decisions and sends day_from = day_to", async () => {
    const b = backend();
    const day = ACTIVE_R1_DAY, n = R1.filter((d) => d.day === day).length;
    expect(n).toBeGreaterThan(0);
    expect(n).toBeLessThan(R1.length);
    const { user } = setup(b, { initialSelected: "R1", initialDay: day });
    await loaded();
    expect(rows()).toHaveLength(R1.length);
    await user.click(panel().getByLabelText(dayLabel(day)));
    await waitFor(() => expect(rows()).toHaveLength(n));
    expect(rows().every((r) => r.day === `d${day}`)).toBe(true);
    expect(decisionCalls(b).at(-1)).toMatchObject({ agent: "R1", day_from: String(day), day_to: String(day) });
    expect(footer()).toHaveTextContent(`Showing ${n} of ${n}`);
  });

  it("moving the scrubber updates the trace while following, and does nothing while not following", async () => {
    const b = backend();
    const { user } = setup(b, { initialSelected: "S1", initialDay: 0 });
    await loaded();
    const callsBefore = b.callsTo("GET", /\/decisions$/).length;
    fireEvent.change(screen.getByRole("slider", { name: "Simulation day" }), { target: { value: "10" } });
    await Promise.resolve();
    expect(b.callsTo("GET", /\/decisions$/)).toHaveLength(callsBefore);          // not following: no refetch
    await user.click(panel().getByLabelText(dayLabel(10)));
    await waitFor(() => expect(rows().map((r) => r.kind)).toContain("went_down"));      // S1 failed on day 10
    expect(rows().every((r) => r.day === "d10")).toBe(true);
    fireEvent.change(screen.getByRole("slider", { name: "Simulation day" }), { target: { value: "25" } });
    await waitFor(() => expect(rows().map((r) => r.kind)).toContain("recovered"));      // and recovered on day 25
    expect(rows().every((r) => r.day === "d25")).toBe(true);
    expect(panel().getByLabelText(dayLabel(25))).toBeChecked();
  });

  it("disabling it restores the full history", async () => {
    const day = ACTIVE_R1_DAY;
    const { user } = setup(backend(), { initialSelected: "R1", initialDay: day });
    await loaded();
    await user.click(panel().getByLabelText(dayLabel(day)));
    await waitFor(() => expect(rows().length).toBeLessThan(R1.length));
    await user.click(panel().getByLabelText(dayLabel(day)));
    await waitFor(() => expect(rows().length).toBe(R1.length));
    expect(panel().getByLabelText(dayLabel(day))).not.toBeChecked();
  });

  it("combines with the kind filter", async () => {
    const b = backend();
    const { user } = setup(b, { initialDay: 11 });
    await loaded();
    await user.selectOptions(kindSel(), "detected_outage");
    await loaded();
    await user.click(panel().getByLabelText(dayLabel(11)));
    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(rows()[0]).toMatchObject({ day: "d11", kind: "detected_outage" });
    expect(decisionCalls(b).at(-1)).toMatchObject({ agent: "M1", kind: "detected_outage", day_from: "11", day_to: "11" });
  });

  it("shows an explicit empty state when the agent decided nothing that day", async () => {
    const { user } = setup(backend(), { initialSelected: "S1", initialDay: QUIET_S1_DAY });
    await loaded();
    expect(S1.some((d) => d.day === QUIET_S1_DAY)).toBe(false);
    await user.click(panel().getByLabelText(dayLabel(QUIET_S1_DAY)));
    expect(await panel().findByText("No decisions match this filter.")).toBeInTheDocument();
    expect(panel().queryByText(/^Showing /)).not.toBeInTheDocument();
  });
});

describe("D. decision trace: loading more", () => {
  it("shows the first 200 of a long history and the exact number remaining", async () => {
    setup(backend(), { initialSelected: "LOGISTICS" });
    await loaded();
    expect(LOG.length).toBeGreaterThan(200);
    expect(rows()).toHaveLength(200);
    expect(footer()).toHaveTextContent(`Showing 200 of ${LOG.length}`);
    expect(panel().getByRole("button", { name: `Load ${LOG.length - 200} more` })).toBeInTheDocument();
  });

  it("loading more appends the next page in order, without duplicates, and then hides the button", async () => {
    const b = backend();
    const { user } = setup(b, { initialSelected: "LOGISTICS" });
    await loaded();
    await user.click(panel().getByRole("button", { name: /Load \d+ more/ }));
    await waitFor(() => expect(rows()).toHaveLength(LOG.length));
    expect(rows().map((r) => r.reason)).toEqual(LOG.map((d) => d.reason));
    expect(footer()).toHaveTextContent(`Showing ${LOG.length} of ${LOG.length}`);
    expect(panel().queryByRole("button", { name: /Load \d+ more/ })).not.toBeInTheDocument();
    expect(decisionCalls(b).at(-1)).toEqual({ limit: "200", agent: "LOGISTICS", offset: "200" });
  });

  it("keeps the active kind filter when loading more", async () => {
    const b = backend();
    const { user } = setup(b, { initialSelected: "LOGISTICS" });
    await loaded();
    await user.selectOptions(kindSel(), "standard");
    await loaded();
    const standard = LOG.filter((d) => d.kind === "standard");
    expect(standard.length).toBeGreaterThan(200);
    expect(footer()).toHaveTextContent(`Showing 200 of ${standard.length}`);
    await user.click(panel().getByRole("button", { name: `Load ${standard.length - 200} more` }));
    await waitFor(() => expect(rows()).toHaveLength(standard.length));
    expect(rows().every((r) => r.kind === "standard")).toBe(true);            // no 'expedite' rows leaked in
    expect(decisionCalls(b).at(-1)).toEqual({ limit: "200", agent: "LOGISTICS", kind: "standard", offset: "200" });
  });

  it("keeps the day filter when loading more", async () => {
    const b = backend();
    // a page-size-sensitive host: serve 2 items per page for this agent to make paging observable on a day filter
    b.on("GET", /\/decisions$/, (c) => {
      const full = b.decisions(c.query);
      const lim = Number(c.query.get("limit")) === 200 ? 2 : 200;
      const off = Number(c.query.get("offset") ?? 0);
      return { json: { ...full, items: b.decisions(new URLSearchParams({ ...Object.fromEntries(c.query), limit: String(lim), offset: String(off) })).items } };
    });
    const { user } = setup(b, { initialSelected: "LOGISTICS", initialDay: 1 });
    await loaded();
    await user.click(panel().getByLabelText("Only day 1 (follows the scrubber)"));
    await loaded();
    const day1 = LOG.filter((d) => d.day === 1).length;
    expect(day1).toBeGreaterThan(2);
    expect(rows()).toHaveLength(2);
    await user.click(panel().getByRole("button", { name: `Load ${Math.min(200, day1 - 2)} more` }));
    await waitFor(() => expect(rows().length).toBeGreaterThan(2));
    expect(rows().every((r) => r.day === "d1")).toBe(true);
    expect(decisionCalls(b).at(-1)).toMatchObject({ agent: "LOGISTICS", day_from: "1", day_to: "1", offset: "2" });
  });

  it("ignores a slow 'Load more' response that arrives after the user switched agent", async () => {
    const b = backend();
    const slow = gate<void>();
    b.on("GET", /\/decisions$/, async (c) => {
      if (c.query.get("offset")) await slow.promise;                 // only the "load more" page is slow
      return { json: b.decisions(c.query) };
    });
    const { user } = setup(b, { initialSelected: "LOGISTICS" });
    await loaded();
    await user.click(panel().getByRole("button", { name: /Load \d+ more/ }));      // pending
    await user.selectOptions(agentSel(), "S1");
    await waitFor(() => expect(rows()).toHaveLength(S1.length));
    await act(async () => { slow.resolve(); await Promise.resolve(); });             // LOGISTICS page 2 arrives late
    await Promise.resolve();
    expect(agentSel()).toHaveValue("S1");
    expect(rows()).toHaveLength(S1.length);                                          // no foreign rows appended
    expect(rows().map((r) => r.reason)).toEqual(S1.map((d) => d.reason));
    expect(footer()).toHaveTextContent(`Showing ${S1.length} of ${S1.length}`);
  });

  it("a double click on 'Load more' fetches the next page once, without duplicate rows", async () => {
    const b = backend();
    const slow = gate<void>();
    b.on("GET", /\/decisions$/, async (c) => {
      if (c.query.get("offset")) await slow.promise;
      return { json: b.decisions(c.query) };
    });
    const { user } = setup(b, { initialSelected: "LOGISTICS" });
    await loaded();
    const btn = panel().getByRole("button", { name: /Load \d+ more/ });
    await user.click(btn);
    await user.click(btn);
    await act(async () => { slow.resolve(); await Promise.resolve(); });
    await waitFor(() => expect(rows()).toHaveLength(LOG.length));
    expect(decisionCalls(b).filter((q) => q.offset === "200")).toHaveLength(1);
    expect(new Set(rows().map((r) => r.reason + r.day)).size).toBe(new Set(LOG.map((d) => d.reason + d.day)).size);
  });

  it("does not offer 'Load more' when everything is already shown", async () => {
    setup(backend(), { initialSelected: "S1" });
    await loaded();
    expect(panel().queryByRole("button", { name: /Load \d+ more/ })).not.toBeInTheDocument();
  });

  it("warns when the stored history has hit the per-agent cap", async () => {
    const b = backend();
    b.on("GET", /\/decisions$/, { json: { total: 1000, kinds: { order: 1000 }, items: R1.slice(0, 3) } });
    setup(b, { initialSelected: "R1" });
    await loaded();
    expect(footer()).toHaveTextContent("history is capped at 1000 decisions per agent");
  });
});

describe("D. decision trace: empty, loading and error states", () => {
  it("shows an explicit empty state for an agent with no decisions", async () => {
    const b = backend();
    b.on("GET", /\/decisions$/, { json: { total: 0, kinds: {}, items: [] } });
    setup(b);
    expect(await panel().findByText("No decisions match this filter.")).toBeInTheDocument();
    expect(within(kindSel()).getAllByRole("option")).toHaveLength(1);                 // only "All decisions (0)"
    expect(kindSel()).toHaveDisplayValue("All decisions (0)");
  });

  it("shows a loading state until the first page arrives, then the decisions", async () => {
    const b = backend();
    const g = gate<void>();
    b.on("GET", /\/decisions$/, async (c) => { await g.promise; return { json: b.decisions(c.query) }; });
    setup(b);
    expect(panel().getByText("Loading decisions…")).toBeInTheDocument();
    expect(document.querySelector(".trace .feed")).toHaveAttribute("aria-busy", "true");
    expect(rows()).toHaveLength(0);
    g.resolve();
    await waitFor(() => expect(rows()).toHaveLength(M1.length));
    expect(panel().queryByText("Loading decisions…")).not.toBeInTheDocument();
  });

  it("shows the server's error, clears the old trace, and recovers with Retry", async () => {
    const b = backend();
    let fail = true;
    b.on("GET", /\/decisions$/, (c) => fail ? { status: 500, json: { detail: "database is locked" } } : { json: b.decisions(c.query) });
    const { user } = setup(b);
    const alert = await panel().findByRole("alert");
    expect(alert).toHaveTextContent("Could not load decisions: database is locked");
    expect(rows()).toHaveLength(0);
    expect(panel().queryByText(/^Showing /)).not.toBeInTheDocument();
    fail = false;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(rows()).toHaveLength(M1.length));
    expect(panel().queryByRole("alert")).not.toBeInTheDocument();
  });

  it("explains an unreachable backend and retries against the same agent and filters", async () => {
    const b = backend();
    let down = false;
    b.on("GET", /\/decisions$/, (c) => down ? { networkError: "Failed to fetch" } : { json: b.decisions(c.query) });
    const { user } = setup(b, { initialSelected: "S1" });
    await loaded();
    down = true;
    await user.selectOptions(kindSel(), "ship");
    const alert = await panel().findByRole("alert");
    expect(alert).toHaveTextContent(/Cannot reach the SupplyMind API/);
    down = false;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(rows().length).toBeGreaterThan(0));
    expect(rows().every((r) => r.kind === "ship")).toBe(true);
    expect(decisionCalls(b).at(-1)).toMatchObject({ agent: "S1", kind: "ship" });
  });

  it("reports a malformed response instead of rendering garbage", async () => {
    const b = backend();
    b.on("GET", /\/decisions$/, { json: { total: 5, items: "nope" } });
    setup(b);
    expect(await panel().findByRole("alert")).toHaveTextContent(/unexpected response for \/runs\/1\/decisions/);
  });

  it("a failed 'Load more' keeps what is shown and offers Retry", async () => {
    const b = backend();
    let fail = false;
    b.on("GET", /\/decisions$/, (c) => fail && c.query.get("offset") ? { status: 503, json: { detail: "overloaded" } } : { json: b.decisions(c.query) });
    const { user } = setup(b, { initialSelected: "LOGISTICS" });
    await loaded();
    fail = true;
    await user.click(panel().getByRole("button", { name: /Load \d+ more/ }));
    const alert = await panel().findByRole("alert");
    expect(alert).toHaveTextContent("overloaded");
    expect(rows()).toHaveLength(200);                    // the first page is still there
    fail = false;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(panel().queryByRole("alert")).not.toBeInTheDocument());
    expect(rows().length).toBeGreaterThan(0);
  });
});
