import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FakeBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";
import { renderWithHistory, viewRun } from "./test/utils";

const run = fx.runs.outage;
const S1 = fx.decisions.S1, M1 = fx.decisions.M1, R2 = fx.decisions.R2;

const open = async () => {
  const b = new FakeBackend().install();
  const ctx = await renderWithHistory(b);
  await viewRun(ctx.user, 1);
  return { b, ...ctx };
};
const section = () => within(screen.getByRole("heading", { name: /^Run #1 / }).closest("section")!);
const graph = () => within(section().getByRole("group", { name: "Supply chain network" }));
const node = (key: string) => graph().getByRole("button", { name: new RegExp(`^${key} `) });
const trace = () => within(section().getByRole("heading", { name: "Agent decision trace" }).closest(".trace") as HTMLElement);
const traceAgent = () => trace().getByRole("combobox", { name: "Trace agent" });
const traceRows = () => [...document.querySelectorAll<HTMLElement>(".trace .dec")];
const setDay = (d: number) => fireEvent.change(section().getByRole("slider", { name: "Simulation day" }), { target: { value: String(d) } });
const settled = () => waitFor(() => {
  expect(document.querySelector(".trace .feed")).toHaveAttribute("aria-busy", "false");
  expect(document.querySelector(".feed:not(.trace-feed)")).toHaveAttribute("aria-busy", "false");
});

describe("B. network designer inside a run: rendering and selecting nodes", () => {
  it("shows the network twice: a read-only overview and an interactive graph for the run", async () => {
    await open();
    const overview = screen.getAllByRole("group", { name: "Supply chain network" });
    expect(overview).toHaveLength(2);
    expect(within(overview[0]).queryAllByRole("button")).toHaveLength(0);                       // network card: informational
    expect(within(overview[1]).getAllByRole("button")).toHaveLength(fx.network.nodes.length);   // run view: selectable
  });

  it("clicking a node selects it, shows it as pressed and filters the event feed to that node", async () => {
    const { user, b } = await open();
    await user.click(node("S1"));
    expect(node("S1")).toHaveAttribute("aria-pressed", "true");
    expect(section().getByText("S1", { selector: ".chip" })).toBeInTheDocument();
    await waitFor(() => expect(b.callsTo("GET", /\/events$/).at(-1)!.query.get("node")).toBe("S1"));
    expect(traceAgent()).toHaveValue("S1");
  });

  it("selecting a different node moves the selection, the filter chip, the event filter and the trace", async () => {
    const { user, b } = await open();
    await user.click(node("S1"));
    await user.click(node("R2"));
    expect(node("R2")).toHaveAttribute("aria-pressed", "true");
    expect(node("S1")).toHaveAttribute("aria-pressed", "false");
    expect(section().queryByText("S1", { selector: ".chip" })).not.toBeInTheDocument();
    expect(section().getByText("R2", { selector: ".chip" })).toBeInTheDocument();
    await waitFor(() => expect(b.callsTo("GET", /\/events$/).at(-1)!.query.get("node")).toBe("R2"));
    await waitFor(() => expect(traceRows()).toHaveLength(R2.length));
    expect(traceAgent()).toHaveValue("R2");
  });

  it("the trace shows the clicked agent's own decisions, not those of the previous agent", async () => {
    const { user } = await open();
    await user.click(node("S1"));
    await waitFor(() => expect(traceRows().some((r) => r.textContent!.includes("plant unavailable"))).toBe(true));
    await user.click(node("M1"));
    await waitFor(() => expect(traceRows()).toHaveLength(M1.length));
    expect(traceRows().some((r) => r.textContent!.includes("plant unavailable"))).toBe(false);
    expect(traceRows().some((r) => r.textContent!.includes("converted raw material") || r.textContent!.includes("units") )).toBe(true);
  });

  it("clicking the selected node again clears the event filter but keeps the trace on that agent", async () => {
    const { user, b } = await open();
    await user.click(node("D1"));
    await user.click(node("D1"));
    expect(node("D1")).toHaveAttribute("aria-pressed", "false");
    expect(section().queryByText("D1", { selector: ".chip" })).not.toBeInTheDocument();
    await waitFor(() => expect(b.callsTo("GET", /\/events$/).at(-1)!.query.has("node")).toBe(false));
    expect(traceAgent()).toHaveValue("D1");
  });

  it("can select a node with the keyboard alone", async () => {
    const { user } = await open();
    node("W1").focus();
    await user.keyboard("{Enter}");
    expect(node("W1")).toHaveAttribute("aria-pressed", "true");
    expect(traceAgent()).toHaveValue("W1");
    await user.keyboard(" ");
    expect(node("W1")).toHaveAttribute("aria-pressed", "false");
  });
});

describe("B. the graph follows the simulation day", () => {
  it("shows end-of-day stock for the chosen day on every non-supplier node", async () => {
    await open();
    expect(section().getByRole("heading", { name: "Event propagation — day 0" })).toBeInTheDocument();
    setDay(12);
    expect(section().getByRole("heading", { name: "Event propagation — day 12" })).toBeInTheDocument();
    const inv = run.timeseries[12].inventory_by_node;
    for (const [key, units] of Object.entries(inv)) {
      expect(node(key)).toHaveAccessibleDescription(new RegExp(`${units} units on hand$`));
      expect(node(key)).toHaveAccessibleName(`${key} inv ${units}`);
    }
  });

  it("marks the failed supplier as down during the outage and only then", async () => {
    await open();
    setDay(5);
    expect(node("S1")).not.toHaveAccessibleDescription(/supplier down/);
    setDay(12);                                          // outage is days 10-25
    expect(node("S1")).toHaveAccessibleDescription(/supplier down$/);
    expect(node("S1")).toHaveAccessibleName("S1 DOWN");
    expect(node("S2")).not.toHaveAccessibleDescription(/supplier down/);
    expect(within(node("S1")).getByText("DOWN")).toBeInTheDocument();
    setDay(25);
    expect(node("S1")).not.toHaveAccessibleDescription(/supplier down/);
  });

  it("the slider spans the run and follow-day mode shows that day's decisions of the selected agent", async () => {
    const { user } = await open();
    const slider = section().getByRole("slider", { name: "Simulation day" });
    expect(slider).toHaveAttribute("max", String(run.timeseries.length - 1));
    await user.click(node("S1"));
    await waitFor(() => expect(traceRows().length).toBe(S1.length));
    setDay(10);
    await user.click(trace().getByLabelText("Only day 10 (follows the scrubber)"));
    await waitFor(() => expect(traceRows().length).toBe(S1.filter((d) => d.day === 10).length));
    expect(traceRows().map((r) => r.querySelector(".t")!.textContent)).toContain("went_down");
    setDay(25);
    await waitFor(() => expect(traceRows().map((r) => r.querySelector(".t")!.textContent)).toContain("recovered"));
    expect(traceRows().every((r) => r.querySelector(".d")!.textContent === "d25")).toBe(true);
  });
});

describe("D. discovering the failure: from the supplier to the buyer", () => {
  it("shows the supplier failing, then the buyer finding out later, in the two agents' own traces", async () => {
    const { user } = await open();
    await user.click(node("S1"));
    await user.selectOptions(trace().getByRole("combobox", { name: "Decision kind" }), "went_down");
    await waitFor(() => expect(traceRows()).toHaveLength(1));
    expect(traceRows()[0]).toHaveTextContent("d10went_downplant unavailable");
    await user.click(node("M1"));
    await user.selectOptions(trace().getByRole("combobox", { name: "Decision kind" }), "detected_outage");
    await waitFor(() => expect(traceRows()).toHaveLength(2));
    expect(traceRows()[0]).toHaveTextContent("d11detected_outageS1 believed unavailable via reject");
    expect(trace().getByText(/^M1 believes:/)).toHaveTextContent(/S1 reliability \d+\.\d%, up/);
  });
});

describe("D. event feed beside the trace", () => {
  it("lists events with day, type, parties, quantity and the reason", async () => {
    await open();
    const feed = document.querySelector(".feed:not(.trace-feed)") as HTMLElement;
    await waitFor(() => expect(feed.querySelectorAll(".ev").length).toBe(fx.events.length));
    const first = fx.events[0];
    const row = feed.querySelector(".ev")!;
    expect(row.querySelector(".d")).toHaveTextContent(`d${first.day}`);
    expect(row.querySelector(".t")).toHaveTextContent(first.type);
    expect(row.querySelector(".r")).toHaveTextContent(first.reason);
  });

  it("filters events by type through the API", async () => {
    const { user, b } = await open();
    await user.selectOptions(section().getByRole("combobox", { name: "Event type filter" }), "STOCKOUT");
    await waitFor(() => expect(b.callsTo("GET", /\/events$/).at(-1)!.query.get("type")).toBe("STOCKOUT"));
  });

  it("reports an event-feed failure without hiding the rest of the run", async () => {
    const b = new FakeBackend().install();
    b.on("GET", /\/events$/, { status: 500, json: { detail: "events unavailable" } });
    const { user } = await renderWithHistory(b);
    await viewRun(user, 1);
    expect(await section().findByText(/Could not load events: events unavailable/)).toBeInTheDocument();
    expect(section().getByRole("heading", { name: "Agent decision trace" })).toBeInTheDocument();
  });

  it("says so when no event matches", async () => {
    const b = new FakeBackend().install();
    b.on("GET", /\/events$/, { json: [] });
    const { user } = await renderWithHistory(b);
    await viewRun(user, 1);
    expect(await section().findByText("No events match this filter.")).toBeInTheDocument();
  });
});
