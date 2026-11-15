import { describe, expect, it } from "vitest";
import { href, parseHash } from "./router";

describe("hash routes", () => {
  it.each([
    ["", { name: "simulate", networkId: null }],
    ["#", { name: "simulate", networkId: null }],
    ["#/", { name: "simulate", networkId: null }],
    ["#/simulate", { name: "simulate", networkId: null }],
    ["#/simulate/7", { name: "simulate", networkId: 7 }],
    ["#/networks", { name: "networks" }],
    ["#/networks/", { name: "networks" }],
    ["#/networks/archived", { name: "archived" }],
    ["#/networks/new", { name: "network-new" }],
    ["#/networks/12", { name: "network", id: 12 }],
    ["#/networks/12?x=1", { name: "network", id: 12 }],
    ["#/runs/3", { name: "run", id: 3 }],
  ])("%s", (hash, route) => expect(parseHash(hash)).toEqual(route));

  it.each(["#/nope", "#/networks/abc", "#/networks/1/extra", "#/runs", "#/runs/x", "#/simulate/x", "#/networks/-1"])("%s is not found", (hash) => {
    expect(parseHash(hash)).toEqual({ name: "not-found", hash });
  });

  it("builders produce hashes that parse back to the same page", () => {
    expect(parseHash(href.network(5))).toEqual({ name: "network", id: 5 });
    expect(parseHash(href.run(9))).toEqual({ name: "run", id: 9 });
    expect(parseHash(href.simulate(2))).toEqual({ name: "simulate", networkId: 2 });
    expect(parseHash(href.simulate())).toEqual({ name: "simulate", networkId: null });
    expect(parseHash(href.newNetwork())).toEqual({ name: "network-new" });
    expect(parseHash(href.archived())).toEqual({ name: "archived" });
    expect(parseHash(href.networks())).toEqual({ name: "networks" });
  });
});
