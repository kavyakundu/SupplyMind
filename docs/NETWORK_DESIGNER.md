# SupplyMind — Network Designer: Audit and Architecture Proposal

**Status (2026-11-15):** Phases 0–4 are **implemented and tested**: backend validation/snapshots/archiving (Phase 0, §14), client foundation (Phase 1), form-based designer (Phase 2), visual canvas (Phase 3) and final integration/verification (Phase 4). §§0–13 are the original audit and proposal and are kept as the record of the reasoning; where they differ from what was built, §14 is authoritative (e.g. the route is `#/networks/ID`, not `#/design/12`; the canvas is a tab next to the forms). **Still planned** (not built): un-archive / permanent delete (needs a maintainer decision, ND-32), undo/redo, multi-select, snap-to-grid, drag-reconnect (ND-34), a Logistics node (decision D1: not in v1). Every "finding" in §2 was verified against the code or by running it.

## 0. Decisions needed from you
| # | Question | Recommendation |
|---|---|---|
| D1 | **Logistics as a node type?** Neither engine has one (see §2.4). | Do **not** add a Logistics node in v1. Show the carrier as lane properties plus an explanatory panel. A real multi-carrier model is an engine project (not implemented). Offering a node that does nothing would mislead users. |
| D2 | **Can incomplete networks be saved (drafts)?** | Yes, via an opt-in `allow_incomplete` flag. Default API behaviour stays strict, so existing clients and tests are unaffected. Running a simulation always requires a complete network. |
| D3 | **Routing:** add a router library, or hash routing? | Hash routing (`#/design/12`), no dependency. |
| D4 | **Lazy-load the designer?** | Yes (`React.lazy`), so the simulation screens do not pay the ~60 kB gzip of the editor library. |

---

## 1. Goal and non-goals
Let users build, configure, validate, save, reopen, edit, duplicate and delete their own networks on a visual canvas, and run both simulation engines on them.
**Non-goals (v1):** a Logistics/carrier node (D1), same-tier lanes (§2.5), engine algorithm changes, multi-user editing, import/export formats, undo/redo (phase 5).

## 2. Audit of the current implementation (verified)

### 2.1 Persistence
`networks(id, name, description, nodes JSON, lanes JSON, created_at)`; `scenarios.network_id → networks`; `runs.scenario_id → scenarios`. Nodes and lanes are schema-less JSON, so **per-node layout and new node fields need no migration**. There is no `updated_at`, no versioning, and **no topology stored with runs**. SQLite foreign keys are not enforced; cascades are done by hand in `delete_network`. Schema creation is `create_all` only (no migrations): adding a column to an existing database file would need an explicit step.
Stored node JSON is **not normalised**: the sample template stores only `key, name, type, capacity, reliability, advertised_reliability, unit_cost` for a supplier — defaults are applied later by `NodeSpec`. A designer must apply the same defaults when loading.

### 2.2 API (reusable)
`POST /api/networks`, `GET /api/networks`, `GET /api/networks/{id}`, `PUT /api/networks/{id}`, `DELETE /api/networks/{id}`, `POST /api/networks/from-template/{id}`. Validation is `check_network` → `validate_network`, which returns plain strings; failures are HTTP 422 `{"detail": {"errors": [str, ...]}}`. **Missing:** dry-run validation, structured/located issues, warnings, usage counts (scenarios/runs) for delete/edit confirmation, a `updated_at`. The TypeScript client (`api.ts`) has only `networks()` and `fromTemplate()`; there is no create/update/delete client.
`NodeIn` mirrors `NodeSpec` with numeric bounds; pydantic silently drops unknown fields, so **a position field must be added to `NodeIn` or it is discarded**.

### 2.3 Node and lane model — what each engine actually reads
Determined by reading `simulation.py`, `agents.py`, `agent_sim.py`.

| Field | Supplier | Manufacturer | Warehouse / Distributor | Retailer | Engine |
|---|---|---|---|---|---|
| `capacity` (units/day) | shipping | production **and** shipping | shipping (throughput) | *unused* | both |
| `initial_inventory` | *unused* | ✔ | ✔ | ✔ | both |
| `reorder_point`, `order_up_to` (s, S) | *unused* | ✔ | ✔ | ✔ | both (agent: used by the `s_S` policy and cold start) |
| `holding_cost` | *not charged* | ✔ | ✔ | ✔ | both |
| `reliability` | ✔ | – | – | – | both |
| `unit_cost` (price) | ✔ | – | – | – | both |
| `advertised_reliability` | ✔ | – | – | – | agent only |
| `bom_ratio` | – | ✔ | – | – | both |
| `demand_mean` | – | – | – | ✔ | both |
| `stockout_penalty` | – | – | – | ✔ | both |
| `unit_price` | – | – | – | ✔ | agent only |
| `storage_capacity` (0 = unlimited) | – | ✔ | ✔ | ✔ | agent only |
| `service_level_z` | – | ✔ | ✔ | ✔ | agent only |

Lanes: `lead_time` (≥1 day), `unit_cost` (shipping cost per unit), `capacity` (units/day) — **all three used by both engines**. There is **no lane reliability and no carrier assignment** in the model.
→ The inspector shows only the fields a node type uses, and badges agent-only fields ("Agent engine only").

### 2.4 "Logistics" is not a node
The agent engine has a single `Logistics` agent that owns every lane's queue; lanes carry the parameters. `NODE_TYPES` has five types. Adding a sixth node type, or per-lane carriers, would require engine changes. (Decision D1.)

### 2.5 Existing validation (`validate_network`) and gaps found by probing
Existing rules: duplicate node keys; unknown type; `order_up_to ≥ reorder_point`; `storage_capacity ≥ 0` and `≥ initial_inventory`; lanes must reference existing nodes; **lanes must flow strictly downstream by tier** (supplier → manufacturer → warehouse → distributor → retailer; skipping tiers is allowed, same-tier is not); `lead_time ≥ 1`; every non-supplier needs an inbound lane. Cycles are impossible because of the tier rule. Both engines call it and raise `ValueError`.

Both engines were run on deliberately odd networks (`backend` venv, 40 days, seed 1):
| Network | `validate_network` | Legacy | Agent | Verdict |
|---|---|---|---|---|
| Duplicate lane S1→M1 (lead 9) | OK | fill **0.52** (baseline 1.00) | 1.00 | **Real defect**: silently changes results; must become an error |
| No retailers / all demand 0 | OK | runs, demand 0, fill 1.0 | same | Meaningless result: must block *running* |
| Supplier with no outbound lane | OK | runs fine | runs fine | Warning only |
| Direct lane supplier → retailer | OK | works | works | Valid, keep allowed |
| Retailer fed by two distributors | OK | works | works | Valid multi-sourcing |
| Node key `R 4:x>y` | OK | runs | runs | Works, but unsafe for URLs/UI: constrain new keys |
| Lane W1→W2 (same tier) | error | raises | raises | Keep rejected (decision order in the legacy engine depends on tier order); explain why in the message |
| Lane capacity 1/day | OK | fill 0.34 | fill 0.35 | Valid (a bottleneck); maybe an informational note |

### 2.6 Frontend
Single page, one 700-line `App.tsx`, `useState`, no router. Networks: a `<select>` and "Load sample network". `Graph.tsx` is a static SVG (tier columns, no positions) used twice: network overview (inert) and the run view (selection, stock, outage state; named/described nodes, keyboard operable, covered by unit, axe and Playwright tests). Tests for networks today: a few backend CRUD/validation tests and the sample-network path in the UI/e2e; **no tests for creating or editing a network from the UI**.

### 2.7 Critical coupling: editing a network corrupts history
Verified in `main.py` and `App.tsx`: runs store **no copy of the topology**; `run_scenario` always uses the *current* network; the run view, agent panels and decision trace read the *current* network; `compare` checks only `network_id`. So after any edit/delete of a node: old runs would show the wrong graph, traces could not select removed agents, re-running a scenario would give different results than the saved run, and two runs of "the same network" could be compared across different topologies. **This must be solved before editing is allowed** (§5.3).

### 2.8 Reusable vs needs extension
| Reuse as is | Extend | New |
|---|---|---|
| `Network`/`Scenario`/`Run` tables, `NodeSpec`/`LaneSpec`, engines, CRUD endpoints, `from-template`, `COLORS`/tier order from `Graph.tsx`, `api.ts` error handling, fake backend and fixture generator, accessibility conventions | `validate_network` (structured issues), `NodeIn` (position), `net_out` (usage, `updated_at`), `Run` (topology snapshot), `compare` (topology check), `RunView` (use the run's snapshot) | dry-run validation endpoint, designer UI, node-field metadata, small schema-initialisation step |

The probe script is not part of the repository (the findings are encoded as regression tests in §8).

## 3. Library evaluation
| Option | Fit | Notes |
|---|---|---|
| **@xyflow/react 12.12.1 (React Flow)** | **Recommended** | MIT; peers `react >=17` (project: 18.3) ✔; deps `@xyflow/system`, `classcat`, `zustand`; TypeScript types included; custom nodes/edges, handles, zoom/pan, selection, delete key, minimap/controls. **Measured** (esbuild, minified, React excluded): **181.7 kB, 60.5 kB gzip** (app today ≈ 160 kB gzip) → mitigated by lazy loading. Ships ARIA configuration, focusable nodes/edges, arrow-key movement of the selected node, Delete key; **connecting two nodes is pointer-only** (click/drag handles) → we must provide an accessible alternative (connections table/form). Needs `ResizeObserver` and layout mocks in jsdom tests. |
| `reactflow` 11 | no | superseded by `@xyflow/react`. |
| Cytoscape 3.35 / AntV G6 5.1 | no | 5.8–7.6 MB unpacked, canvas/WebGL based (hard to make accessible and to test), no React-native node rendering. |
| Custom SVG editor | no | zoom/pan/selection/hit-testing/edge routing/accessibility is exactly what we would be rebuilding. The existing `Graph.tsx` stays for read-only run visualisation. |

## 4. User workflows
1. **Create:** *Networks → New network* (blank) or *Start from sample / duplicate*. Palette buttons add nodes (auto-named `S1, M1, W1, D1, R1…`, placed in the tier column). Select a node → inspector. Connect nodes by dragging handle→handle **or** by the *Connections* panel (source, target, lead time, cost, capacity → *Add connection*). Invalid directions are refused with the reason ("lanes flow supplier → manufacturer → warehouse → distributor → retailer").
2. **Validate:** issues panel (errors vs warnings, each clickable to select the node/lane) updates as you edit (debounced server dry-run). Save is disabled while errors exist unless *Save as draft* is chosen (D2).
3. **Save / reopen / edit:** explicit *Save*; unsaved-changes guard on navigation. If the network has runs, a notice says they keep the topology they ran on.
4. **Duplicate:** *Duplicate* → name "Copy of …", opens the copy.
5. **Delete:** confirmation dialog stating how many scenarios and runs will be deleted with it; confirm by typing nothing more than a clear button (destructive-styled), cancellable.
6. **Simulate:** *Open in Simulate* switches to the scenario builder with that network selected. A draft/incomplete network cannot be run (explained inline).

## 5. Backend architecture

### 5.1 Structured validation (single source of truth)
Add `validate_network_issues(nodes, lanes) -> list[Issue]` in `engine/models.py`; `Issue = {severity: "error"|"warning", code, message, node?, lane?: [source, target], field?}`. Keep `validate_network()` as a wrapper returning the error messages (engines and existing tests unchanged).
| Severity | Rule (code) |
|---|---|
| error | existing rules (unchanged messages) + **duplicate lane** (`duplicate_lane`) + key empty/too long |
| error → *incomplete* when drafts allowed | non-supplier without inbound lane (`no_upstream`) |
| warning | no outbound lane for a non-retailer (`no_downstream`); supplier-chain unreachable (`no_supply_path`); retailer `demand_mean = 0`; non-supplier with `reorder_point = order_up_to = 0` (no stock policy); `storage_capacity` below `order_up_to`; single supplier for a manufacturer (`single_source`, informational); key with characters outside `[A-Za-z0-9_]` |
| **run-blocking** (`ready = false`, checked at scenario creation/run, not at save) | no supplier; no retailer with `demand_mean > 0` (`no_demand`) |
Rules are never added merely because a structure is unusual (direct supplier→retailer lanes and multi-sourcing stay valid).

### 5.2 API changes (additive; existing calls and tests keep working)
| Endpoint | Change |
|---|---|
| `POST /api/networks/validate` **(new)** | dry run: body like `NetworkIn`, returns `{issues: [...], ready: bool}`; persists nothing. Needed for live feedback; avoids duplicating rules in TypeScript. |
| `POST /api/networks`, `PUT /api/networks/{id}` | optional `allow_incomplete` (default false → current strict behaviour and 422 format). Responses gain `issues`, `ready`. 422 bodies keep `detail.errors` (strings) and add `detail.issues`. |
| `GET /api/networks`, `GET /api/networks/{id}` | add `updated_at`, `scenario_count`, `run_count` (for delete/edit confirmation). |
| `NodeIn` | add optional `x`, `y` (canvas position); engines ignore them. |
| `POST /api/scenarios`, `POST /api/scenarios/{id}/run` | refuse a network that is not `ready` (HTTP 422 with the issues). |
| `GET /api/runs/{id}` | add `network` (topology snapshot, §5.3; null for old runs). |
| `POST /api/compare` | 422 if two runs have different topology hashes; warning when a run has no snapshot. |
| Duplicate | **no new endpoint**: the client does `GET` + `POST` with a new name. |

### 5.3 Topology snapshots (protects history)
Add nullable `runs.network_snapshot` JSON `{name, nodes, lanes, hash}` written at run time (nodes/lanes normalised through `NodeSpec`, layout excluded). `hash` covers only simulation-relevant fields, so moving a node on the canvas does **not** make runs "incomparable". `RunView`, `AgentPanels` and the trace use `run.network ?? currentNetwork`. Old runs (no snapshot) keep today's behaviour. Re-running a scenario after an edit uses the current network and records its own snapshot.
Add `networks.updated_at`. Both columns are added by a small idempotent startup step `ensure_schema()` (`PRAGMA table_info` → `ALTER TABLE … ADD COLUMN`), tested against a copy of a database created by the current schema. (Adopting Alembic is left for later.)

## 6. Frontend architecture
* **Navigation:** top-level `Simulate | Design` (`role="tablist"`); hash route `#/design/<id>`; no new dependency.
* **Code layout** (`src/designer/`, lazy-loaded): `NetworkDesigner.tsx` (page, load/save/duplicate/delete), `designerReducer.ts` (nodes, lanes, selection, dirty flag — pure, unit-tested), `nodeFields.ts` (per-type field metadata: label, unit, min/max/step, default, "advanced", "agent engine only"; a backend contract test checks it against the pydantic bounds), `Canvas.tsx` (React Flow wrapper, custom node styled like `Graph.tsx` with the same name/description accessibility contract), `Palette.tsx`, `Inspector.tsx`, `ConnectionsPanel.tsx` (**the accessible alternative to dragging**), `IssuesPanel.tsx`. (Original proposal. Some of these files were created under different names or locations, and `Palette.tsx`, `Inspector.tsx` and `ConnectionsPanel.tsx` were not created under these names; §14 describes the layout that was built.)
* **State:** reducer + `useEffect`-driven debounced validation; server state via new `api.ts` functions (`createNetwork`, `updateNetwork`, `deleteNetwork`, `validateNetwork`, `getNetwork`). No global store.
* **Reuse:** `COLORS`, tier order, `Network` types, `ApiError`, error/loading conventions, CSS tokens. `Graph.tsx` is **not** replaced (run view stays as is).
* **Accessibility:** every canvas action has a non-canvas equivalent (WCAG 2.5.7): add node (palette), connect (connections panel), delete (inspector button), move (arrow keys; position fields in inspector). Nodes keep the "name = visible text, description = details" convention. Delete via keyboard asks no confirmation for single nodes (undo arrives in phase 5) but warns when it removes connections.
* **Responsive:** below ~900 px the canvas becomes pan/zoom with a stacked inspector; full editing remains possible through the panels; no horizontal page overflow (checked at 320/375 px).
* **Consistency:** same cards, buttons, spacing and colours as the current UI.

## 7. Simulation integration and compatibility
No engine algorithm changes. Saved designer networks are plain `nodes`/`lanes` JSON consumed by both engines through `NodeSpec`/`LaneSpec`. Sample networks, previously saved networks and previously saved runs keep working unchanged (runs without a snapshot behave as today). Agent-only fields are saved but ignored by the legacy engine (badged in the inspector).

## 8. Testing strategy
| Layer | Tests |
|---|---|
| Backend validator | one test per rule/code and severity; duplicate-lane regression run through **both engines**; `allow_incomplete` semantics; `ready` gating on scenario creation/run; existing validation tests unchanged and passing |
| Backend API/DB | validate endpoint; strict default preserved; `x`,`y` round-trip; usage counts; snapshot written/returned; compare topology guard; **migration test on a database file created by the current schema**; delete cascade unchanged |
| Contract | generated fixtures extended with validate/issue payloads (existing mechanism); `nodeFields.ts` vs pydantic bounds |
| Frontend unit | reducer (add/move/connect/disconnect/delete/rename-propagation/dirty); field visibility per node type (no irrelevant fields); connection rules |
| Frontend component | inspector, connections panel, issues panel (severity, click-to-select), save/open/duplicate/delete flows, unsaved-changes guard, error/loading states, axe, keyboard-only path |
| Canvas | thin React Flow wrapper tested in jsdom with the required mocks; behaviour mostly via the reducer |
| Browser (Playwright) | build a network from scratch (palette + connections panel + one drag), save, reload, reopen, run both engines, edit and confirm old runs still show their original graph, duplicate, delete with confirmation; keyboard-only build; real-browser axe; 375/320 px overflow |
| Regression | the existing 243 backend, 183 frontend and 16 browser tests keep passing at every phase |

## 9. Implementation phases (recommended order)
0. **Backend foundation** (no UI): structured validator, duplicate-lane error, readiness, `allow_incomplete`, validate endpoint, `x`/`y`, `updated_at` + counts, snapshot column + `ensure_schema()`, compare guard, tests, fixtures.
1. **Client foundation:** `api.ts` functions/types, fake backend + fixtures, `nodeFields.ts`, reducer and its tests.
2. **Form-based designer (no canvas):** inspector, connections panel, issues panel, save/open/duplicate/delete, navigation/hash route. Fully usable and accessible on its own.
3. **Canvas:** React Flow integration, custom nodes, drag-connect, move/zoom/pan/delete, layout persistence, lazy chunk.
4. **Integration:** snapshots in the run view and compare, readiness gating in the scenario builder, Playwright workflows, docs.
5. **Later:** undo/redo, multi-select, JSON import/export, templates gallery, Logistics (needs engine work).

## 10. Files expected to change
**Backend:** `engine/models.py` (issues, rules), `engine/__init__.py`, `schemas.py` (`x`,`y`, `allow_incomplete`), `orm.py` (2 columns), `db.py` (`ensure_schema`), `main.py` (validate endpoint, responses, readiness, snapshot, compare), plus new/extended tests in `backend/tests/` and `frontend_fixtures.py`.
**Frontend:** `App.tsx` (navigation, run view uses snapshot), `api.ts` (types, functions), `styles.css`, `vite.config.ts` (none expected), new `src/designer/*` and tests, `src/test/fakeBackend.ts` + fixtures, `e2e/*`, `package.json`/lockfile.
**Docs:** this file, `TECHNICAL_ARCHITECTURE.md` and `README.md`.

## 11. Dependencies
Frontend: `@xyflow/react@^12.12` (+ transitive `@xyflow/system`, `classcat`, `zustand`). Backend: none.

## 12. Potential breaking changes
Intentionally none for existing API clients: all additions are optional or additive. Behavioural changes to be aware of:
1. **Duplicate lanes become an error** (they currently run with silently wrong results). A previously saved network that contains one will return 422 with a clear message when run; saved runs are unaffected.
2. **Networks without suppliers or demand cannot be run** (they currently "succeed" with zero demand).
3. **`compare` can now refuse runs whose topologies differ** (only possible after the designer allows edits).
4. Responses gain extra fields (`issues`, `ready`, `updated_at`, counts, `network`); the TypeScript response guards are written to tolerate additions.

## 13. Risks and trade-offs
| Risk | Mitigation / trade-off |
|---|---|
| Editing vs history | snapshots (§5.3); topology hash ignores layout |
| Bundle +60 kB gzip | lazy-load the designer chunk; simulation screens unaffected |
| Pointer-only connecting in React Flow | connections panel as first-class accessible path; tested keyboard-only |
| jsdom cannot lay out React Flow | logic in a pure reducer; thin wrapper; real behaviour covered by Playwright |
| Rule duplication between Python and TypeScript | server-side dry-run validation is the single source (debounced); client checks only required/numeric ranges via field metadata, guarded by a contract test |
| Schema change without migrations | idempotent `ensure_schema()` + migration test on an old DB file; Alembic stays a separate item |
| Draft networks complicate semantics | opt-in flag; default strict; run endpoints always require `ready` |
| Same-tier lanes (e.g. regional → local warehouse) disallowed | engine constraint (legacy decision order); message explains; lifting it is engine work (agent engine is order-independent, legacy is not) |
| Key renames break scenario disruption targets | inspector warns when scenarios exist; rename updates lanes in the editor; scenario re-validation errors surface in the UI |
| Large networks (100+ nodes) | React Flow handles this; validation is O(nodes + lanes) |


---

## 14. Implementation status (updated 2026-11-15)

Decisions **D1–D4 approved**: no Logistics node (it stays the engine-level agent); drafts via opt-in `allow_incomplete`; hash routing with no router dependency; lazy-loaded designer. Additional **non-negotiable requirement: simulation history is immutable** — every run stores the exact topology and scenario configuration it executed with; edits to the network never change historical results, comparisons, metrics or decision traces.

### Phase 0 (backend foundation) — IMPLEMENTED and tested
| Task | What exists |
|---|---|
| ND-01 structured validation | `engine/models.py`: `Issue`, `validate_network_issues()`, `blocking()`, `is_ready()`; `validate_network()` kept as the string wrapper both engines use. Errors carry a **stage** (`structure` / `completeness` / `readiness`); warnings never block. |
| ND-02 duplicate lanes | `duplicate_lane` structure error; **both engines now refuse** such networks (regression test through both engines). |
| ND-03 warnings + readiness | errors `no_supplier`, `no_demand` (readiness); warnings `no_downstream`, `no_supply_path`, `zero_demand`, `no_stock_policy`, `storage_below_policy`, `single_source`, `unusual_key`. Extra value checks (negative capacities, reliability outside 0–1, `bom_ratio ≤ 0`, lane capacity/cost). Unusual-but-valid structures (direct supplier→retailer, multi-sourcing, bottleneck lanes) are not reported. |
| ND-04 dry run | `POST /api/networks/validate` → `{issues, ready, can_save, can_save_draft}`; invalid field values become located `invalid_field` issues; persists nothing. |
| ND-05 drafts | `allow_incomplete` (request body field, default false). Strict default behaviour, error strings and 422 shape are unchanged (`detail.errors` strings, plus new `detail.issues`). Structural errors block saving even for drafts; readiness never blocks saving. Network responses gain `issues` and `ready`. |
| Readiness gating | `POST /api/scenarios` and `POST /api/scenarios/{id}/run` return 422 (with issues) unless the network has **no errors of any stage** — drafts and incomplete/no-demand/no-supplier networks can never be simulated, including re-runs after a later edit. |
| ND-06 layout | optional `x`, `y` on nodes; round-trips; ignored by both engines; excluded from snapshots and the hash. |
| ND-07 usage | `updated_at`, `scenario_count`, `run_count` on network responses (grouped queries for the list). |
| ND-08 snapshots | `runs.network_snapshot` (JSON) written once at run time: normalised nodes (all simulation fields), lanes, the scenario configuration (name, horizon, seed, disruptions, policy), a topology hash, `reconstructed` flag, capture time. `GET /api/runs/{id}` returns it as `network`; run lists and compare rows carry `network_hash`. Nothing in the API updates a snapshot. |
| ND-09 schema | `db.ensure_schema()` (called at startup): creates tables, adds `networks.updated_at` and `runs.network_snapshot` to old databases via idempotent `ALTER TABLE`, then **backfills snapshots for runs that predate them** (labelled `reconstructed: true`). Tested on a database created with the previous release's exact DDL. |
| ND-10 compare | 422 when two runs have different topology hashes; warning if a run has no snapshot. |
| ND-11 fixtures | fixture generator/contract test extended (validate payloads, draft network, strict 422, not-ready 422); regenerated frontend fixtures. **Partial:** the node-field-metadata ↔ pydantic-bounds check waits for `nodeFields.ts` (ND-14). |

**Immutability, precisely.** A run's snapshot, metrics, time series, events and decisions are stored per run and never rewritten. Tests edit a network heavily after runs exist (rename, change parameters, delete a node and its lane, move everything, add a supplier) and assert the run, all its events, all agents' decision traces and any comparison are byte-identical afterwards; re-running a scenario after an edit creates a *new* run with its own snapshot. Layout/name-only edits do not change the topology hash, so runs stay comparable; simulation-relevant edits do, so runs on different topologies are refused by compare.

### Deviations from the proposal
`allow_incomplete` is a body field (not a query flag); `can_save`/`can_save_draft` were added to the dry-run response; the snapshot also stores the scenario configuration (not only the topology); readiness is re-checked on every run (not only at scenario creation); `network_hash` is exposed on run lists and compare rows.

### Not implemented yet (planned)
Nothing from the original phase plan is outstanding except what is listed under *Known limitations* of Phases 2–4 below (undo/redo and other deferred canvas features, un-archive, permanent delete). The text of §§4–9 describes the plan; the Phase 1–4 sections below describe what exists.

### Known limitations and open questions
1. **Resolved 2026-11-15: deleting a network never deletes history.** Networks without runs are deleted; networks with runs are archived (read-only, history and comparisons intact). See `TECHNICAL_ARCHITECTURE.md` §11 and ND-30. Section 4 step 5 (delete dialog counting deleted runs) is superseded: the dialog must say "archive" when `run_count > 0` (ND-31). Not implemented: un-archive, permanent delete.
2. **Reconstructed snapshots** (pre-existing runs) are rebuilt from the network as it was when the migration ran. They are exact unless someone edited the network through the API earlier; they are labelled `reconstructed` so the UI can say so.
3. Snapshots add about 6 KB per run to the database.
4. `ensure_schema()` handles only these three additive columns (`networks.updated_at`, `networks.archived_at`, `runs.network_snapshot`); general migrations (Alembic) are left for later. SQLite foreign keys are still not enforced.
5. Intentional behaviour changes: duplicate lanes are errors (previously silently accepted); running requires a complete, valid network with supply and demand; compare can refuse runs of different topologies.

### Phase 1 — client foundation (implemented 2026-11-15; no UI yet)
* `api.ts`: `Network` now carries `issues`, `ready`, `updated_at`, `scenario_count`, `run_count`, `archived`, `archived_at`; new `Issue`, `NetworkBody`, `ValidateResult`; functions `network`, `createNetwork`, `updateNetwork`, `validateNetwork`, `deleteNetwork` (resolves `{outcome: "deleted"}` for 204 or `{outcome: "archived", network}` for 200), `networkRuns`, and `networks(status?)` (no query string by default, so the old request is unchanged). Responses are runtime-checked (`isNetwork`, `isValidateResult`).
* `network.ts`: tier order, key prefixes, `connectionRule` (downstream only). `Graph.tsx` now imports `TIERS` from it.
* `nodeFields.ts`: field definitions (label, unit, bounds, step, default, advanced, help), per-type relevance with scope (`both` / `agent` / `legacy`), starter values for new nodes, `fieldProblem`, `nextKey`.
* `designerReducer.ts` (pure): load/save baseline, add/move/update/rename/delete node, connect/update/disconnect lane, auto-layout, selection, `isDirty` (fingerprint compare, so undoing an edit by hand clears it), `toPayload`. Refusals explain themselves (`connectionProblem`, `renameProblem`, `lanesTouching`).
* **Relevance is proven, not assumed** (`backend/tests/test_node_relevance.py`, 71 tests): every tunable field of every node type is perturbed in three scenarios and both engines are compared. It corrected the original findings in §2: retailer `reorder_point`/`order_up_to` are **classic-engine only** (the agent engine uses a demand-forecast base-stock policy for retailers; (s,S) is only a fallback for nodes without demand history), and `advertised_reliability` also matters for manufacturers, warehouses and distributors (agent engine, when buyers learn from claims), not only suppliers. The inspector therefore tags engine-specific fields.
* Not changed on purpose: the type of an existing node cannot be edited (delete and re-add); non-supplier `unit_cost`/`reliability` stay hidden (they only matter in multi-source networks).
* Tests: frontend 244 (61 new: api 10, node fields 24, reducer 27); mutation check 16/16 killed; backend 440.

### Phase 2 — form-based designer (implemented 2026-11-15)
**Navigation** (hash routes, no router dependency): `#/simulate[/ID]` (the existing page), `#/networks` (list), `#/networks/new`, `#/networks/ID` (designer, or the read-only view when archived), `#/networks/archived`, `#/runs/ID`. Unknown addresses show a not-found page. Leaving a dirty designer is guarded for in-app links, the browser back/forward buttons (the old address is restored and a dialog asks) and page unload. The designer pages are a separate lazy chunk (36.5 kB, 11 kB gzip; main bundle unchanged apart from the shell).
**Designer** (`src/designer/`): network name/description; per-type node palette; node list with problem badges; node inspector (name, key rename that rewrites lanes, only the fields relevant to the type, advanced fields folded, engine-specific fields tagged, inline range errors, delete with a list of the connections that go with it); connections panel (direction shown as `S1 → M1` with names, editable lead time/cost/capacity, remove, add form with live reason for refused connections: duplicate, backwards, self); validation panel (the backend dry run, debounced 300 ms, stale answers ignored; grouped *Must be fixed before saving* / *Incomplete* / *Needed before it can run* / *Warnings*; "Show" selects the node or lane); SVG preview; save (full or draft depending on the backend's verdict, never client-side rules beyond direction/duplicates/ranges), reopen, duplicate, delete.
**Delete / archive dialog:** re-fetches the network's counts when opened; with runs it says the network will be *archived instead of deleted* (read-only, history stays, cannot be undone in this version, no permanent delete); without runs it says *permanently deleted*. The outcome comes from the API (204 deleted / 200 archived), so a stale page still does the right thing.
**Archived networks:** listed on `#/networks/archived`; the detail page is read-only (structure table and preview, no editing controls, no simulate) and lists the network's runs with compare and View. `#/runs/ID` shows any run, archived network or not.
**Run view reads snapshots (ND-23):** the run list now carries each run's `scenario` (from its snapshot) and the run detail's `network`. The simulation page builds its history from `GET /api/runs?network_id=` and each run's own scenario (live scenario rows are only a fallback for a run without one); the run view, event feed filters, agent panels and decision trace draw nodes/lanes/agents from `run.network`; a note states the capture time and whether the snapshot was reconstructed. Comparisons were already snapshot-based. A not-ready (draft) network cannot be simulated from the UI (message + disabled Run + link to the designer) and the backend still refuses.
**Defects found while building:** stored lanes may omit defaulted fields (the template has no lane capacity), which rendered an empty, invalid field — now defaulted on load; lane controls were named differently from their visible text (axe `label-content-name-mismatch`); archiving the network being edited from its own address did not reload the page (same-route navigation now remounts).
**Known limitations:** a node's type cannot be changed (delete and re-add); no un-archive or permanent delete (ND-32); no undo/redo; the unsaved-changes guard cannot stop closing a browser tab silently on every browser (it uses the standard `beforeunload` prompt); programmatic navigation while dirty is guarded in code but unreachable from the current UI, so untested.
**Tests:** backend 441; frontend 310 unit/component (Designer 42, router 22, api networks 10, node fields, reducer); Playwright 28 (12 new). Mutation check on the new UI: 18 deliberate breakages, all caught except one defensive path (dirty programmatic `go`).

### Phase 3 — visual canvas (implemented 2026-11-15)
**What it is:** a second view of the *same* designer state. The header (name, save, duplicate, delete, status) is shared; below it, tabs **Forms** (Phase 2, default) and **Canvas**. The view is remembered in the address (`#/networks/5?view=canvas`, written with `replaceState`, so no history entries and no unsaved-changes prompt). The canvas and its library (`@xyflow/react` 12.12.1, pinned) are a separate lazy chunk loaded only when the Canvas tab opens (181.9 kB, 58 kB gzip; the main bundle grew by about 2 kB; the designer pages chunk is 41.7 kB).
**One model, no duplicate logic:** `Canvas.tsx` owns no network data. React Flow nodes/edges are *derived* from `DesignerState` on every render; every interaction dispatches the same reducer actions the forms use (`moveNode`, `select`, `connect`, `disconnect`, `deleteNode`, `addNode` with an optional position). The only local canvas state is the measured size of each node (a rendering cache) and the message explaining a refused connection. Connection rules are `connectionProblem()` (the one used by the forms); the library only asks `isValidConnection`, and the reducer re-checks.
**Interactions:** drag a palette item (or click it) to add a node; drag from a node's right dot to another node's left dot to connect (suppliers have no incoming dot, retailers no outgoing one); invalid attempts (backwards, duplicate, self) are refused and explained in a live region; click/Enter selects a node or a lane; Delete removes the selection (node deletion goes through the same confirmation dialog as the forms, listing the connections that go with it; edges attached to a selected node are removed only after confirming); drag moves nodes; scroll zooms, drag pans; Fit to view, Auto-arrange (tier columns), zoom controls, a mini-map once there are more than four nodes; an empty canvas shows instructions.
**Custom nodes/edges:** `SupplyNode` shows key, name, tier label and colour, and only the facts that apply to the tier (`summaryFor`: supplier reliability + capacity; manufacturer capacity + stock; warehouse stock + storage; distributor stock + capacity; retailer demand + stock), plus an error/warning count from the backend validation. `LaneEdge` is a curve with an arrowhead, labelled `lead time d · cost`, dashed red when it has a problem.
**Details panel:** selecting a node shows the same `NodeEditor` as the forms (fields for its type, key rename, numeric *Canvas position* X/Y, delete); selecting a lane shows `LaneEditor` (lead time, cost, capacity, remove). Below 900 px the panel is a bottom drawer that opens on selection and closes with a button; the canvas itself never causes horizontal overflow (checked at 820, 375 and 320 px).
**Layout persistence:** positions are the existing optional `x`/`y`, rounded to integers on save. A network without positions gets tier-column positions when opened (this is *not* a change); moving a node is a change (the dirty flag compares against the saved state, so moving a node back clears it) and uses the existing leave confirmation. Positions are excluded from validation requests (moving a node does not re-validate) and from run snapshots and the topology hash.
**Accessibility:** the canvas is never the only way: every action exists in the Forms view, and the details panel has numeric position fields. Nodes are keyboard-focusable (Tab), Enter selects, arrow keys move the focused selected node; nodes and edges have descriptive accessible names; focus rings are visible; the tab strip uses the tabs pattern with arrow keys. axe-core finds no violations on the canvas (desktop, with a selection, with the dialog open).
**Defects found while building:** (1) the topology hash compared `10` and `10.0` as different (see ND-33) — a real, pre-existing bug that would have made editing an unchanged network break comparisons; (2) React Flow lists the edges attached to a selected node in its delete request, which removed lanes *before* the confirmation — fixed; (3) the library's `fitView` on an initially empty canvas made the viewport jump after the first drop — now only applied when opening a network that already has nodes.
**Tests:** frontend 365 unit/component (new: custom node/edge/canvas 29, designer-canvas synchronisation 19, summaries and bounds) using a jsdom stand-in for the library, which records the callbacks the canvas passes so tests can invoke what React Flow would; Playwright 41 (13 new, real library and real backend): build visually, edit in the side panel, switch to Forms and see identical data, save, reload with the exact layout, validate, simulate; refused connections; delete flows; dirty/guard; hash unchanged by layout; zoom/pan/fit; keyboard; axe; 820/375/320 px. Backend 444 (+3 for the hash). Mutation check: 11 deliberate breakages of the canvas code, all caught.
**Known limitations:** no undo/redo, multi-select, snap-to-grid or end-point reconnect by dragging; Auto-arrange is a fixed grid by tier (it can overlap long names, not nodes); the library's attribution link is shown; touch dragging is untested (the library supports it); mini-map is hidden for four or fewer nodes; programmatic navigation while dirty remains untested; the real library is not exercised in jsdom (Playwright covers it).

### Phase 4 — final integration and verification (2026-11-15)
**Both engines through the browser** (`e2e/phase4.spec.ts`): a network is built on the canvas (two suppliers, a manufacturer, a warehouse, two retailers, five lanes, dropped and connected with the real mouse), configured in the details panel (supplier capacity/reliability, retailer demand, a lane's lead time), validated (the UI shows the backend verdict; the test also asks the validate endpoint), saved, and run through the **classic** engine and then the **independent-agent** engine with the same seed and an outage on S1. Assertions are invariants, not numbers: legacy `total_served + lost_sales = total_demand`, fill rate in 0..1, no decision trace; agent unit conservation, one agent per designed node plus Logistics, a non-empty trace per agent, S1 "went down" on its own day and M1 detects it later; the UI's KPIs equal the API's. Both runs keep their own immutable snapshot (same topology hash, different policy, own scenario name, no layout in the snapshot), and editing the network afterwards changes neither run, its events nor its decisions; the run page still draws the network as it ran.
**Duplicate connections in a real browser:** dragging from S1's outgoing dot to M1's incoming dot when S1 → M1 exists is refused with "S1 already supplies M1", the lane keeps its edited values (checked on the canvas, in the Forms view and after saving), and the graph stays usable (a node can be moved, a different valid lane can be added, the message goes away, the network saves). The same attempt from the form is refused too.
**Regression coverage (all green):** form editing, canvas/forms synchronisation, layout persistence, validation, drafts, archived read-only (UI and API), history surviving edits and archiving **for both engines** (runs, events, decision traces and the comparison are byte-identical after a canvas edit and after archiving), comparison from snapshots, decision traces, and the duplicate-network button (the copy has every stored value, the same topology hash, and editing it never touches the original). A browser test also proves lazy loading: the simulation page downloads neither the designer nor the graph library; the form designer downloads its pages but not the graph library; opening the Canvas tab downloads the library.
**Defects found:** after archiving from an address that carried the view (`#/networks/5?view=canvas`) the designer stayed on screen with its dialog open (the router treated it as the same page) — `go()` now reloads the page when only the address differs; the shared `runSimulation` e2e helper can return the previous run's id when a run is already on screen (a helper race, worked around in the new tests with `runNext`).
**Bundle review** (production build, gzip): main `index` 582 kB (168 kB) — Recharts and its dependencies (lodash, d3-*, decimal.js-light, react-smooth...) are about two thirds of it, React DOM most of the rest, the app itself about 60 kB of source; `pages` (designer) 41.7 kB (12.7 kB), loaded on the first designer route; `Canvas` 181.9 kB (58 kB) + 15.9 kB CSS (2.7 kB), loaded only when the Canvas tab opens (React Flow 228 kB + system 152 kB of source, d3 selection/zoom/drag). Runtime dependencies are four (`react`, `react-dom`, `recharts`, `@xyflow/react`) and all are used; there is no unused package. The only avoidable weight is Recharts on the first page (about 350 kB minified / 110 kB gzip): it could be lazy-loaded with the run view, but the simulation page is the landing page and charts appear right after the first run, so it was **deliberately not split** (no measured problem; the Vite "chunk over 500 kB" warning is acknowledged). Revisit if first-load time matters.
**Verification (final):** backend 444 passed; frontend typecheck clean, 366 unit/component tests; production build OK; Playwright 47 tests (16 original + 12 designer + 13 canvas + 6 Phase 4).
