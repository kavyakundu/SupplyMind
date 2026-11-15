import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AgentPanels, describeDisruption, describePolicy } from "./App";
import type { Metrics } from "./api";
import { fx } from "./test/fixtures";
import { money, pct } from "./test/utils";

const M = fx.runs.outage.metrics;
const net = fx.network;
const table = (heading: string | RegExp) => within(screen.getByRole("heading", { name: heading }).nextElementSibling as HTMLElement);
const cells = (tr: Element) => [...tr.querySelectorAll("td")].map((c) => c.textContent);

describe("C. agent panels: information and detection", () => {
  it("summarises the failure-signalling regime and detection quality", () => {
    const { container } = render(<AgentPanels m={M} net={net} />);
    const info = M.information!;
    const p = container.querySelector(".agent-panels p.muted")!;
    expect(p).toHaveTextContent("Failure signalling: explicit");
    expect(p).toHaveTextContent(`status updates lag ${info.status_delay}d`);
    expect(p).toHaveTextContent(`Average detection lag ${info.avg_detection_lag}d, worst ${info.max_detection_lag}d`);
    expect(p).toHaveTextContent(`${info.false_suspicions} false suspicions`);
    expect(p).toHaveTextContent(`${info.never_detected} buyer-outage pairs never detected`);
  });

  it("lists who noticed the outage, when, how late and through which channel", () => {
    render(<AgentPanels m={M} net={net} />);
    const rows = [...document.querySelectorAll(".agent-panels table")][0].querySelectorAll("tbody tr");
    const dets = M.information!.detections;
    expect(rows).toHaveLength(dets.length);
    expect(cells(rows[0])).toEqual(["M1", "S1", "11", "1d", "reject"]);
    expect(cells(rows[1])).toEqual(["M1", "S1", "12", "2d (re-probe)", "reject"]);       // later probes are labelled, not counted as discoveries
  });

  it("labels a false alarm instead of a lag", () => {
    const m: Metrics = { ...M, information: { ...M.information!, detections: [{ buyer: "W1", supplier: "M1", day: 30, channel: "overdue", lag: null, false: true }] } };
    render(<AgentPanels m={m} net={net} />);
    expect(screen.getByText("false alarm")).toBeInTheDocument();
  });

  it("describes silent failure detection without mentioning status updates", () => {
    const m: Metrics = { ...M, information: { ...M.information!, outage_signalling: "silent" } };
    const { container } = render(<AgentPanels m={m} net={net} />);
    expect(container.querySelector(".agent-panels p.muted")).toHaveTextContent("Failure signalling: silent");
    expect(container.querySelector(".agent-panels p.muted")).toHaveTextContent("missing acknowledgements and late deliveries");
    expect(container.querySelector(".agent-panels p.muted")).not.toHaveTextContent("status updates lag");
  });

  it("shows an em dash when no detection lag exists and omits the detections table", () => {
    const m: Metrics = { ...M, information: { ...M.information!, detections: [], avg_detection_lag: null, max_detection_lag: null } };
    const { container } = render(<AgentPanels m={m} net={net} />);
    expect(container.querySelector(".agent-panels p.muted")).toHaveTextContent("Average detection lag —d, worst —d");
    expect(screen.queryByRole("columnheader", { name: "Believed unavailable" })).not.toBeInTheDocument();
  });

  it("caps the detections table at eight rows", () => {
    const many = Array.from({ length: 12 }, (_, i) => ({ buyer: "M1", supplier: "S1", day: i, channel: "status", lag: i, false: false }));
    render(<AgentPanels m={{ ...M, information: { ...M.information!, detections: many } }} net={net} />);
    expect([...document.querySelectorAll(".agent-panels table")][0].querySelectorAll("tbody tr")).toHaveLength(8);
  });
});

describe("C. agent panels: beliefs, bullwhip, logistics", () => {
  it("compares what each multi-supplier buyer believes with the catalogue claim and the truth", () => {
    render(<AgentPanels m={M} net={net} />);
    expect(screen.getByRole("heading", { name: "Supplier beliefs vs. truth (end of run)" })).toBeInTheDocument();
    const t = [...document.querySelectorAll(".agent-panels table")][1];
    expect([...t.querySelectorAll("th")].map((h) => h.textContent)).toEqual(
      ["Buyer", "Supplier", "Believed reliability", "Catalogue claim", "True", "Believed fill", "Observed lead", "Status belief"]);
    const rows = [...t.querySelectorAll("tbody tr")].map(cells);
    const b = M.agents!.M1.beliefs!;
    expect(rows).toEqual([
      ["M1", "S1", pct(b.S1.reliability), pct(0.95), pct(0.95), pct(b.S1.fill), `${b.S1.lead}d`, b.S1.status],
      ["M1", "S2", pct(b.S2.reliability), pct(0.9), pct(0.9), pct(b.S2.fill), `${b.S2.lead}d`, b.S2.status],
    ]);
  });

  it("only lists buyers that have a choice of supplier (single-source retailers/warehouses are omitted)", () => {
    render(<AgentPanels m={M} net={net} />);
    const t = [...document.querySelectorAll(".agent-panels table")][1];
    expect(new Set([...t.querySelectorAll("tbody tr")].map((r) => r.querySelector("td")!.textContent))).toEqual(new Set(["M1"]));
  });

  it("shows an em dash for an unobserved lead and a missing catalogue claim", () => {
    const m: Metrics = { ...M, agents: { M1: { type: "manufacturer", beliefs: { S1: { reliability: 0.5, fill: 1, lead: null, status: "suspect", orders: 0, late: 0, rejects: 0, silent: 0 }, S9: { reliability: 0.5, fill: 1, lead: null, status: "up", orders: 0, late: 0, rejects: 0, silent: 0 } } } } };
    render(<AgentPanels m={m} net={net} />);
    const rows = [...[...document.querySelectorAll(".agent-panels table")][1].querySelectorAll("tbody tr")].map(cells);
    expect(rows[0][6]).toBe("—");
    expect(rows[1].slice(3, 5)).toEqual(["—", "—"]);          // S9 is not in the network: no claim, no truth
    expect(rows[0][7]).toBe("suspect");
  });

  it("shows the bullwhip ratio per tier", () => {
    render(<AgentPanels m={M} net={net} />);
    const t = table(/^Bullwhip effect/);
    const tiers = Object.entries(M.bullwhip!.ratio);
    expect(within(t.getByRole("table")).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Tier", ...tiers.map(([k]) => k)]);
    expect(cells(t.getByRole("table").querySelector("tbody tr")!)).toEqual(["ratio", ...tiers.map(([, v]) => (v === null ? "—" : `${v}×`))]);     // short fixture runs: bullwhip is "not estimated" (null)
  });

  it("shows a dash for tiers without orders", () => {
    render(<AgentPanels m={{ ...M, bullwhip: { demand_cv: 0.1, ratio: { retailer: 2.1, manufacturer: null } } }} net={net} />);
    expect(cells(table(/^Bullwhip effect/).getByRole("table").querySelector("tbody tr")!)).toEqual(["ratio", "2.1×", "—"]);
  });

  it("summarises logistics decisions, expedite premium and message volumes", () => {
    const { container } = render(<AgentPanels m={M} net={net} />);
    const text = container.querySelector(".agent-panels p:last-of-type")!.textContent!;
    expect(text).toContain("4 expedite");
    expect(text).toContain("243 standard");
    expect(text).toContain(`expedite premium ${money(M.logistics!.costs.expedite)}`);
    expect(text).toContain(`${M.messages!.ORDER} ORDER`);
    expect(text).toContain(`${M.messages!.STATUS} STATUS`);
  });
});

describe("C. agent panels: missing or empty data", () => {
  const bare = (patch: Partial<Metrics>) => ({ ...M, information: undefined, agents: undefined, bullwhip: undefined, logistics: undefined, messages: undefined, ...patch }) as Metrics;

  it("renders without crashing when every agent-engine section is absent", () => {
    render(<AgentPanels m={bare({})} net={net} />);
    expect(screen.getByRole("heading", { name: "What the agents knew and when" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Supplier beliefs/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Average detection lag/)).not.toBeInTheDocument();
    expect(screen.getByText(/Shipments: —/)).toBeInTheDocument();
  });

  it("omits the beliefs table when no agent holds beliefs", () => {
    render(<AgentPanels m={bare({ agents: { S1: { type: "supplier" }, R1: { type: "retailer", beliefs: {} } } })} net={net} />);
    expect(screen.queryByRole("heading", { name: /Supplier beliefs/ })).not.toBeInTheDocument();
  });

  it("omits the beliefs table when no buyer has more than one supplier", () => {
    render(<AgentPanels m={bare({ agents: { R1: { type: "retailer", beliefs: { D1: { reliability: 1, fill: 1, lead: 1, status: "up", orders: 1, late: 0, rejects: 0, silent: 0 } } } } })} net={net} />);
    expect(screen.queryByRole("heading", { name: /Supplier beliefs/ })).not.toBeInTheDocument();
  });

  it("tolerates an empty network", () => {
    render(<AgentPanels m={M} net={{ ...net, nodes: [], lanes: [] }} />);
    const rows = [...[...document.querySelectorAll(".agent-panels table")][1].querySelectorAll("tbody tr")].map(cells);
    expect(rows[0].slice(3, 5)).toEqual(["—", "—"]);          // no node data to compare beliefs against
  });
});

describe("C. all supported agent types are represented", () => {
  it("the fixture network contains every agent type, and the engine reports a summary for each node", () => {
    expect(new Set(net.nodes.map((n) => n.type))).toEqual(new Set(["supplier", "manufacturer", "warehouse", "distributor", "retailer"]));
    for (const n of net.nodes) expect(M.agents![n.key].type).toBe(n.type);
  });
});

describe("setup descriptions", () => {
  it("describes each disruption type compactly", () => {
    expect(describeDisruption({ type: "supplier_outage", start: 10, duration: 15, target: "S1", magnitude: 1 })).toBe("Supplier outage S1 · day 10–25");
    expect(describeDisruption({ type: "supplier_outage", start: 0, duration: 5, target: null, magnitude: 0.4, ramp: 2 })).toBe("Supplier outage all · day 0–5 (40% capacity lost) · ramp 2d");
    expect(describeDisruption({ type: "demand_spike", start: 5, duration: 5, target: "R1", magnitude: 2 })).toBe("Demand spike R1 · day 5–10 ×2");
    expect(describeDisruption({ type: "transport_delay", start: 1, duration: 9, target: null, magnitude: 4 })).toBe("Transport delay all · day 1–10 +4d");
    expect(describeDisruption({ type: "capacity_loss", start: 2, duration: 3, target: "W1", magnitude: 0.25 })).toBe("Capacity loss W1 · day 2–5 (25% left)");
  });

  it("describes legacy and agent policies and what differs between them", () => {
    expect(describePolicy({ engine: "legacy", rerouting: true })).toBe("legacy engine (omniscient)");
    expect(describePolicy({})).toBe("legacy engine (omniscient)");          // scenarios saved before the engine key existed
    expect(describePolicy({ engine: "legacy", rerouting: false })).toBe("legacy engine (omniscient) · no rerouting");
    expect(describePolicy({ engine: "agent" })).toBe("agent engine · base_stock · failure signals: explicit (2d lag) · trust: observed · reroutes · expedite");
    expect(describePolicy({ engine: "agent", replenishment: "s_S", outage_signalling: "silent", learning: "advertised", rerouting: false, expedite: false }))
      .toBe("agent engine · s_S · failure signals: silent · trust: advertised · no rerouting · no expedite");
    expect(describePolicy({ engine: "agent", outage_signalling: "explicit", status_delay: 9 })).toContain("(9d lag)");
  });
});
