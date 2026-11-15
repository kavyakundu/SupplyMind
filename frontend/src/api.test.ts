import { describe, expect, it } from "vitest";
import { ApiError, api } from "./api";
import { FakeBackend } from "./test/fakeBackend";
import { fx } from "./test/fixtures";

const backend = () => new FakeBackend().withHistory().install();

describe("api client: success paths follow the real contract", () => {
  it("returns parsed JSON for lists and objects", async () => {
    backend();
    expect((await api.networks())[0].nodes).toHaveLength(10);
    expect((await api.run(1)).timeseries.length).toBe(40);
    const page = await api.decisions(1, { agent: "S1" });
    expect(page.total).toBe(fx.decisions.S1.length);
  });

  it("sends decisions filters as query parameters, with the default page size", async () => {
    const b = backend();
    await api.decisions(1, { agent: "M1", kind: "order", day_from: "3", day_to: "3", offset: "200" });
    const q = b.calls.at(-1)!.query;
    expect(Object.fromEntries(q)).toEqual({ limit: "200", agent: "M1", kind: "order", day_from: "3", day_to: "3", offset: "200" });
  });

  it("posts compare with the run ids", async () => {
    const b = backend();
    await api.compare([2, 1]);
    expect(b.calls.at(-1)!.body).toEqual({ run_ids: [2, 1] });
  });
});

describe("api client: every failure becomes an ApiError with a usable message", () => {
  const message = async (p: Promise<unknown>) => (await p.then(() => { throw new Error("did not reject"); }, (e) => e)) as ApiError;

  it("joins backend validation errors from detail.errors", async () => {
    backend().on("POST", /\/api\/scenarios$/, { status: 422, json: fx.scenario422 });
    const e = await message(api.createScenario({}));
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(422);
    expect(e.message).toBe(fx.scenario422.detail.errors.join("; "));
  });

  it("uses a string detail as-is (404)", async () => {
    backend();
    const e = await message(api.run(999));
    expect(e.status).toBe(404);
    expect(e.message).toBe("Run 999 not found");
  });

  it("explains an unreachable backend instead of 'Failed to fetch'", async () => {
    backend().on("GET", /\/api\/networks$/, { networkError: "Failed to fetch" });
    const e = await message(api.networks());
    expect(e.message).toMatch(/Cannot reach the SupplyMind API/);
    expect(e.message).toMatch(/Is the backend running/);
  });

  it("falls back to the HTTP status for non-JSON error bodies", async () => {
    backend().on("GET", /\/api\/runs$/, { status: 502, text: "<html>Bad gateway</html>" });
    expect((await message(api.runs())).message).toMatch(/502|Bad/i);
  });

  it("handles authorization failures (401/403) like any other error status", async () => {
    backend().on("GET", /\/api\/networks$/, { status: 401, json: { detail: "Not authenticated" } });
    const e = await message(api.networks());
    expect([e.status, e.message]).toEqual([401, "Not authenticated"]);
    backend().on("GET", /\/api\/networks$/, { status: 403, json: { detail: "Forbidden" } });
    expect((await message(api.networks())).message).toBe("Forbidden");
  });

  it("rejects an empty 200 body", async () => {
    backend().on("GET", /\/api\/networks$/, { text: "" });
    expect((await message(api.networks())).message).toBe("The server returned an empty response.");
  });

  it("rejects invalid JSON", async () => {
    backend().on("GET", /\/api\/networks$/, { text: "{not json" });
    expect((await message(api.networks())).message).toBe("The server returned a response that is not valid JSON.");
  });

  it.each([
    ["a list endpoint returning an object", "GET", /\/api\/networks$/, { json: {} }, () => api.networks()],
    ["a run without a timeseries", "GET", /\/api\/runs\/1$/, { json: { id: 1, metrics: {} } }, () => api.run(1)],
    ["a decisions page without items", "GET", /\/decisions$/, { json: { total: 3, kinds: {} } }, () => api.decisions(1, {})],
    ["a decisions page with a non-numeric total", "GET", /\/decisions$/, { json: { total: "3", kinds: {}, items: [] } }, () => api.decisions(1, {})],
    ["a compare result with no rows", "POST", /\/api\/compare$/, { json: { rows: [], warnings: [] } }, () => api.compare([1, 2])],
    ["the run list containing a non-run", "GET", /\/api\/runs$/, { json: [1, 2] }, () => api.runs()],
    ["null for an object endpoint", "POST", /\/api\/scenarios$/, { json: null }, () => api.createScenario({})],
  ] as const)("rejects %s", async (_name, method, re, reply, call) => {
    backend().on(method, re, reply);
    expect((await message(call())).message).toMatch(/unexpected response/);
  });

  it("accepts a 204 without a body", async () => {
    backend().on("POST", /\/api\/scenarios$/, { status: 204 });
    await expect(api.createScenario({})).resolves.toBeUndefined();
  });
});
