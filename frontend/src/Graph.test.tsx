import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import Graph from "./Graph";
import type { NodeT } from "./api";
import { fx } from "./test/fixtures";

const { nodes, lanes } = fx.network;
const x = (el: HTMLElement | SVGElement) => Number(/translate\(([\d.]+),/.exec(el.getAttribute("transform")!)![1]);

describe("Graph: rendering the supply chain network", () => {
  it("draws every node, one column per tier from suppliers (left) to retailers (right)", () => {
    render(<Graph nodes={nodes} lanes={lanes} onSelect={() => {}} />);
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(nodes.length);
    const col = (key: string) => x(screen.getByRole("button", { name: new RegExp(`^${key} `) }));
    expect(col("S1")).toBe(col("S2"));                                   // same tier, same column
    const tiers = [col("S1"), col("M1"), col("W1"), col("D1"), col("R1")];
    expect(tiers).toEqual([...tiers].sort((a, b) => a - b));              // left to right
    expect(new Set(tiers).size).toBe(5);                                  // five distinct columns
  });

  it("names each node with its visible text and describes it fully for assistive technology", () => {
    render(<Graph nodes={nodes} lanes={lanes} onSelect={() => {}} />);
    const s1 = screen.getByRole("button", { name: "S1 suppl" });                 // name == what is drawn on the node
    expect(s1).toHaveAccessibleDescription("PrimeParts Co, supplier");
    expect(screen.getByRole("button", { name: "R3 retai" })).toHaveAccessibleDescription("Store South-1, retailer");
  });

  it("draws one arrow per valid lane and ignores lanes that reference unknown nodes", () => {
    const { container } = render(<Graph nodes={nodes} lanes={[...lanes, { source: "S1", target: "NOPE", lead_time: 1, unit_cost: 1, capacity: 1 }]} />);
    expect(container.querySelectorAll("line")).toHaveLength(lanes.length);
  });

  it("shows on-hand stock and marks a down supplier, in both the visible text and the description", () => {
    render(<Graph nodes={nodes} lanes={lanes} onSelect={() => {}} inventory={{ M1: 42, R1: 0 }} down={new Set(["S1"])} />);
    expect(screen.getByRole("button", { name: "S1 DOWN" })).toHaveAccessibleDescription("PrimeParts Co, supplier, supplier down");
    expect(screen.getByRole("button", { name: "M1 inv 42" })).toHaveAccessibleDescription("Central Factory, manufacturer, 42 units on hand");
    expect(within(screen.getByRole("button", { name: /^S1 / })).getByText("DOWN")).toBeInTheDocument();
    expect(within(screen.getByRole("button", { name: /^M1 / })).getByText("inv 42")).toBeInTheDocument();
  });

  it("accessible names always contain the node's visible text (WCAG label-in-name)", () => {
    render(<Graph nodes={nodes} lanes={lanes} onSelect={() => {}} inventory={{ M1: 7 }} down={new Set(["S2"])} />);
    for (const b of screen.getAllByRole("button")) {
      const visible = [...b.querySelectorAll("text")].map((t) => t.textContent!.trim()).join(" ");
      expect(b).toHaveAccessibleName(visible);
    }
  });

  it("highlights a retailer with zero stock but not one with stock", () => {
    render(<Graph nodes={nodes} lanes={lanes} onSelect={() => {}} inventory={{ R1: 0, R2: 5 }} />);
    const stroke = (key: string) => screen.getByRole("button", { name: new RegExp(`^${key} `) }).querySelector("rect")!.getAttribute("stroke");
    expect(stroke("R1")).toBe("#dc2626");
    expect(stroke("R2")).toBe("none");
  });

  it("renders an empty network without crashing", () => {
    render(<Graph nodes={[]} lanes={[]} onSelect={() => {}} />);
    expect(screen.getByRole("group", { name: "Supply chain network" })).toBeInTheDocument();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("skips a node of an unknown type instead of crashing the page", () => {
    const bad: NodeT[] = [...nodes, { key: "X1", name: "Mystery", type: "teleporter" }];
    render(<Graph nodes={bad} lanes={lanes} onSelect={() => {}} />);
    expect(screen.getAllByRole("button")).toHaveLength(nodes.length);
    expect(screen.queryByRole("button", { name: /X1/ })).not.toBeInTheDocument();
  });
});

describe("Graph: selection", () => {
  it("selects a node on click and a different node on a second click", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const { rerender } = render(<Graph nodes={nodes} lanes={lanes} onSelect={onSelect} selected={null} />);
    await user.click(screen.getByRole("button", { name: /^S1 / }));
    expect(onSelect).toHaveBeenLastCalledWith("S1");
    rerender(<Graph nodes={nodes} lanes={lanes} onSelect={onSelect} selected="S1" />);
    await user.click(screen.getByRole("button", { name: /^R2 / }));
    expect(onSelect).toHaveBeenLastCalledWith("R2");
    rerender(<Graph nodes={nodes} lanes={lanes} onSelect={onSelect} selected="R2" />);
    expect(screen.getByRole("button", { name: /^R2 / })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /^S1 / })).toHaveAttribute("aria-pressed", "false");
  });

  it("clicking the selected node again clears the selection", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<Graph nodes={nodes} lanes={lanes} onSelect={onSelect} selected="M1" />);
    await user.click(screen.getByRole("button", { name: /^M1 / }));
    expect(onSelect).toHaveBeenCalledWith(null);
  });

  it("is operable from the keyboard: Tab reaches nodes, Enter and Space select", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<Graph nodes={nodes} lanes={lanes} onSelect={onSelect} />);
    await user.tab();
    expect(screen.getByRole("button", { name: /^S1 / })).toHaveFocus();      // first node in DOM order
    await user.keyboard("{Enter}");
    expect(onSelect).toHaveBeenLastCalledWith("S1");
    await user.tab();
    expect(screen.getByRole("button", { name: /^S2 / })).toHaveFocus();
    await user.keyboard(" ");
    expect(onSelect).toHaveBeenLastCalledWith("S2");
    expect(onSelect).toHaveBeenCalledTimes(2);
  });

  it("ignores other keys", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<Graph nodes={nodes} lanes={lanes} onSelect={onSelect} />);
    await user.tab();
    await user.keyboard("a{ArrowRight}{Escape}");
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("is purely informational without onSelect: not focusable, not clickable", async () => {
    const user = userEvent.setup();
    render(<Graph nodes={nodes} lanes={lanes} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.getAllByRole("img").length).toBe(nodes.length);
    await user.tab();
    expect(document.body).toHaveFocus();
  });
});
