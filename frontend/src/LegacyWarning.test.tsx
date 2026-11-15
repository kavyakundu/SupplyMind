import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FakeBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";
import { loadSample, renderApp } from "./test/utils";

const engine = () => screen.getByRole("combobox", { name: "Engine" });

describe("PC-36: legacy-engine warning in the scenario builder", () => {
  it("the fixture network (parallel suppliers) carries a warning from the real API", () => {
    expect(fx.network.legacy_engine_warnings?.map((w) => w.tier)).toEqual(["supplier"]);
    expect(fx.network.legacy_engine_warnings![0].message).toMatch(/single best-ranked source.*ignores its capacity/);
  });

  it("is shown only after the legacy engine is selected, explains the limitation, and does not block running", async () => {
    new FakeBackend().install();
    const { user } = renderApp();
    await loadSample(user);
    expect(engine()).toHaveDisplayValue(/Agent/);                                         // the agent engine is the default
    expect(screen.queryByText(/reference model and is limited/)).not.toBeInTheDocument();
    await user.selectOptions(engine(), "legacy");
    expect(await screen.findByRole("note", { name: "Legacy engine limitation" })).toHaveTextContent(/reference model and is limited on this network/);
    expect(screen.getByText(/ignores its capacity/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /run simulation/i })).toBeEnabled();
    await user.selectOptions(engine(), "agent");
    expect(screen.queryByText(/reference model and is limited/)).not.toBeInTheDocument();
  });

  it("is not shown for a network without parallel nodes", async () => {
    const b = new FakeBackend().install();
    b.on("POST", /from-template/, () => ({ status: 201, json: { ...structuredClone(fx.network), id: 9, legacy_engine_warnings: [] } }));
    const { user } = renderApp();
    await loadSample(user);
    await user.selectOptions(engine(), "legacy");
    expect(screen.queryByText(/reference model and is limited/)).not.toBeInTheDocument();
  });

  it("the legacy option is labelled as a reference engine", async () => {
    new FakeBackend().install();
    const { user } = renderApp();
    await loadSample(user);
    expect(screen.getByRole("option", { name: /Legacy \(reference/ })).toBeInTheDocument();
  });
});
