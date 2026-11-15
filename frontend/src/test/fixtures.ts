/** Typed access to fixtures generated from the REAL backend (backend/tests/frontend_fixtures.py). */
import type { Batch, CompareResult, Decision, DecisionPage, EventT, Job, Network, Trial, Run, RunSummary, Scenario, ValidateResult } from "../api";
import batches from "./fixtures/batches.json";
import compareHorizon422 from "./fixtures/compare_horizon_422.json";
import compareOk from "./fixtures/compare_ok.json";
import compareSeedWarning from "./fixtures/compare_seed_warning.json";
import decisions from "./fixtures/decisions.json";
import events from "./fixtures/events.json";
import eventsStockout from "./fixtures/events_stockout.json";
import network from "./fixtures/network.json";
import networkArchived from "./fixtures/network_archived.json";
import networkArchived409 from "./fixtures/network_archived_409.json";
import networkDraft from "./fixtures/network_draft.json";
import networkStrict422 from "./fixtures/network_strict_422.json";
import jobs from "./fixtures/jobs.json";
import laneSchema from "./fixtures/lane_schema.json";
import positionSchema from "./fixtures/position_schema.json";
import nodeRelevance from "./fixtures/node_relevance.json";
import nodeSchema from "./fixtures/node_schema.json";
import notFound404 from "./fixtures/not_found_404.json";
import runs from "./fixtures/runs.json";
import runsList from "./fixtures/runs_list.json";
import scenario422 from "./fixtures/scenario_422.json";
import scenarioNotReady422 from "./fixtures/scenario_not_ready_422.json";
import scenarios from "./fixtures/scenarios.json";
import validateIssues from "./fixtures/validate_issues.json";
import validateOk from "./fixtures/validate_ok.json";

const cast = <T,>(x: unknown) => x as T;

export const fx = {
  network: cast<Network>(network),
  scenarios: cast<Scenario[]>(scenarios),
  runsList: cast<RunSummary[]>(runsList),
  runs: cast<{ outage: Run; baseline: Run; legacy: Run; other_seed: Run; long: Run }>(runs),
  events: cast<EventT[]>(events),
  eventsStockout: cast<EventT[]>(eventsStockout),
  decisions: cast<Record<string, Decision[]>>(decisions),
  /** One real background-job response per status (PC-07). */
  jobs: cast<Record<"queued" | "running" | "completed" | "failed" | "cancelled", Job>>(jobs),
  /** Real Monte-Carlo batch responses (PC-08): `*_trials` are the matching trial lists; `queued_detail` is GET of a batch before any trial ran. */
  batches: cast<Record<"queued" | "queued_detail" | "paired_completed" | "monte_carlo_completed" | "partial_failed" | "cancelled" | "running", Batch>
    & Record<"paired_trials" | "monte_carlo_trials" | "partial_trials" | "running_trials", Trial[]>>(batches),
  compareOk: cast<CompareResult>(compareOk),
  compareSeedWarning: cast<CompareResult>(compareSeedWarning),
  compareHorizon422: cast<{ detail: { errors: string[] } }>(compareHorizon422),
  scenario422: cast<{ detail: { errors: string[] } }>(scenario422),
  notFound404: cast<{ detail: string }>(notFound404),
  networkDraft: cast<Network>(networkDraft),
  networkArchived: cast<Network>(networkArchived),
  networkArchived409: cast<{ detail: { errors: string[] } }>(networkArchived409),
  networkStrict422: cast<{ detail: { errors: string[]; issues: Network["issues"] } }>(networkStrict422),
  scenarioNotReady422: cast<{ detail: { errors: string[] } }>(scenarioNotReady422),
  validateOk: cast<ValidateResult>(validateOk),
  validateIssues: cast<ValidateResult>(validateIssues),
  /** Pydantic bounds of every tunable node field, generated from the backend. */
  nodeSchema: cast<Record<string, { minimum?: number; maximum?: number; exclusiveMinimum?: number; default: number | null }>>(nodeSchema),
  positionSchema: cast<Record<string, { minimum?: number; maximum?: number }>>(positionSchema),
  laneSchema: cast<Record<string, { minimum?: number; maximum?: number; default: number | null }>>(laneSchema),
  /** field -> "both" | "agent" | "legacy" per node type; proven against both engines by backend/tests/test_node_relevance.py. */
  nodeRelevance: cast<Record<string, Record<string, "both" | "agent" | "legacy">>>(nodeRelevance),
};

export type { DecisionPage };

/** Ids in the fixtures: scenario/run N share an id. */
export const IDS = { outage: 1, baseline: 2, legacy: 3, otherSeed: 4, long: 5 } as const;
