import { describe, expect, it } from "vitest";
import { ApiError, api } from "./api";
import { FakeBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";

const backend = () => new FakeBackend().withHistory().install();
const body = () => ({ name: "Mine", nodes: structuredClone(fx.network.nodes), lanes: structuredClone(fx.network.lanes) });

describe("api client: network designer endpoints", () => {
  it("lists active networks by default and asks for archived ones explicitly", async () => {
    const b = backend();
    await api.networks();
    expect(b.calls.at(-1)!.query.has("status")).toBe(false);          // old behaviour: no query string at all
    await api.networks("archived");
    expect(b.calls.at(-1)!.query.get("status")).toBe("archived");
    await api.networks("all");
    expect(b.calls.at(-1)!.query.get("status")).toBe("all");
  });

  it("gets one network with its issues, readiness and usage counts", async () => {
    backend();
    const n = await api.network(1);
    expect(n.ready).toBe(true);
    expect(n.run_count).toBe(5);                                  // derived from the 5 saved runs
    await expect(api.network(99)).rejects.toMatchObject({ status: 404 });
  });

  it("validates as a dry run and returns located issues", async () => {
    const b = backend();
    b.validation = structuredClone(fx.validateIssues);
    const v = await api.validateNetwork(body());
    expect(b.calls.at(-1)).toMatchObject({ method: "POST", path: "/api/networks/validate" });
    expect(v.can_save).toBe(false);
    expect(v.issues.some((i) => i.severity === "error" && i.node)).toBe(true);
    expect(b.networks).toHaveLength(1);                                // nothing persisted
  });

  it("creates and updates a network, sending the body as given", async () => {
    const b = backend();
    const made = await api.createNetwork(body());
    expect(made.id).toBeGreaterThan(1);
    expect(b.calls.at(-1)!.body.name).toBe("Mine");
    const edited = await api.updateNetwork(made.id, { ...body(), name: "Renamed" });
    expect(edited.name).toBe("Renamed");
    expect(b.calls.at(-1)).toMatchObject({ method: "PUT", path: `/api/networks/${made.id}` });
  });

  it("surfaces the backend's refusal of an invalid network with its messages", async () => {
    const b = backend();
    b.validation = structuredClone(fx.validateIssues);
    const err = await api.createNetwork(body()).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(422);
    expect(err.message).toContain("capacity");
  });

  it("saves a draft only when asked to", async () => {
    const b = backend();
    b.validation = { issues: fx.networkDraft.issues, ready: false, can_save: false, can_save_draft: true };
    await expect(api.createNetwork(body())).rejects.toMatchObject({ status: 422 });
    const draft = await api.createNetwork({ ...body(), allow_incomplete: true });
    expect(draft.ready).toBe(false);
  });

  it("deleting a network without runs reports 'deleted'", async () => {
    const b = backend();
    const fresh = await api.createNetwork(body());
    expect(await api.deleteNetwork(fresh.id)).toEqual({ outcome: "deleted" });
    expect(b.networks.some((n) => n.id === fresh.id)).toBe(false);
  });

  it("deleting a network with runs reports 'archived' and keeps its history", async () => {
    const b = backend();
    const out = await api.deleteNetwork(1);
    expect(out.outcome).toBe("archived");
    if (out.outcome === "archived") expect(out.network.archived).toBe(true);
    expect(b.runs).toHaveLength(5);
    expect(await api.networks()).toEqual([]);                            // hidden from the default list
    expect((await api.networks("archived")).map((n) => n.id)).toEqual([1]);
    expect((await api.networkRuns(1)).map((r) => r.id).sort()).toEqual([1, 2, 3, 4, 5]);
  });

  it("an archived network refuses edits, new scenarios and runs with 409", async () => {
    backend();
    await api.deleteNetwork(1);
    await expect(api.updateNetwork(1, body())).rejects.toMatchObject({ status: 409, message: expect.stringContaining("archived") });
    await expect(api.createScenario({ network_id: 1, name: "x", horizon: 30, seed: 1 })).rejects.toMatchObject({ status: 409 });
    await expect(api.runScenario(1)).rejects.toMatchObject({ status: 409 });
    expect((await api.run(1)).metrics).toBeTruthy();                      // history stays readable
  });

  it("rejects malformed network responses instead of crashing later", async () => {
    const b = backend();
    b.on("GET", /\/api\/networks$/, { json: [{ id: 1, name: "x" }] });
    await expect(api.networks()).rejects.toThrow(/unexpected response/);
    b.on("POST", /\/networks\/validate$/, { json: { issues: "nope" } });
    await expect(api.validateNetwork(body())).rejects.toThrow(/unexpected response/);
    b.on("DELETE", /\/api\/networks\/1$/, { json: { id: 1 } });
    await expect(api.deleteNetwork(1)).rejects.toThrow(/unexpected response/);
  });
});
