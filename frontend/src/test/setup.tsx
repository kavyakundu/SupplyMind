import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { jobPolling } from "../Jobs";

// jsdom has no layout engine: recharts' ResponsiveContainer measures 0x0 and spams warnings. Charts are third-party
// rendering; the data feeding them is covered by the KPI/table assertions, so render a labelled placeholder.
vi.mock("recharts", async (orig) => {
  const actual = await orig<typeof import("recharts")>();
  return { ...actual, ResponsiveContainer: ({ children }: { children?: unknown }) => <div data-testid="chart" aria-hidden="true">{children ? null : null}</div> };
});

// axe-core probes <canvas> for icon-font detection; jsdom has none and logs "Not implemented". Returning null is its documented fallback.
HTMLCanvasElement.prototype.getContext = (() => null) as unknown as HTMLCanvasElement["getContext"];

class ResizeObserverStub { observe() {} unobserve() {} disconnect() {} }
(globalThis as { ResizeObserver?: unknown }).ResizeObserver ??= ResizeObserverStub;

// Lazy-loaded pages are transformed on first use; findBy* must tolerate that when many test files run in parallel.
configure({ asyncUtilTimeout: 5000 });

// Job status is polled; tests do not wait a real second between polls.
jobPolling.ms = 15;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
