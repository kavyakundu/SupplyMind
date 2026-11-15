import { lazy, Suspense, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { api, ApiError, Issue, Network } from "../api";
import ConfirmDialog from "../ConfirmDialog";
import { blankState, fromNetwork, isDirty, lanesTouching, reducer, toPayload } from "../designerReducer";
import Graph from "../Graph";
import { isNodeType, NodeType, TIERS, TYPE_LABEL } from "../network";
import { href } from "../router";
import { useShell } from "../Root";
import IssuesPanel, { headline, resultOf, Validation } from "./IssuesPanel";
import LaneEditor from "./LaneEditor";
import LanesPanel from "./LanesPanel";
import NodeEditor from "./NodeEditor";
import { TextField } from "./fields";
import { fmtDate } from "./pages";

const VALIDATE_DELAY_MS = 300;
// The graph editor (and its library) is loaded only when the canvas view is opened.
const Canvas = lazy(() => import("./canvas/Canvas"));

type View = "forms" | "canvas";
const viewFromUrl = (): View => (/[?&]view=canvas\b/.test(window.location.hash) ? "canvas" : "forms");
/** Remember the view in the address without creating history entries or triggering the router. */
const writeView = (v: View) => {
  const base = window.location.hash.split("?")[0];
  window.history.replaceState(null, "", v === "canvas" ? `${base}?view=canvas` : base);
};

/** Create or edit a network with forms. State lives in `designerReducer`; validation is the backend's (dry run). */
export default function NetworkDesigner({ initial }: { initial: Network | null }) {
  const shell = useShell();
  const [state, dispatch] = useReducer(reducer, initial, (n) => (n ? fromNetwork(n) : blankState()));
  const [server, setServer] = useState<Network | null>(initial);
  const [validation, setValidation] = useState<Validation>(state.nodes.length ? { status: "checking" } : { status: "empty" });
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [dialog, setDialog] = useState<null | "delete">(null);
  const [fresh, setFresh] = useState<Network | null>(null);          // up-to-date counts for the delete dialog
  const [freshError, setFreshError] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [justAdded, setJustAdded] = useState(false);
  const seq = useRef(0);
  const [view, setView] = useState<View>(viewFromUrl);
  const [deleteKey, setDeleteKey] = useState<string | null>(null);
  const changeView = (v: View) => { setView(v); writeView(v); };

  const dirty = isDirty(state);
  useEffect(() => { shell.setDirty(dirty); }, [dirty, shell]);
  useEffect(() => () => shell.setDirty(false), [shell]);

  // Debounced dry-run validation by the backend. Results of superseded requests are ignored.
  const structureKey = useMemo(() => JSON.stringify([state.nodes.map(({ x: _x, y: _y, ...n }) => n), state.lanes]), [state.nodes, state.lanes]);
  useEffect(() => {
    if (state.nodes.length === 0) { setValidation({ status: "empty" }); return; }
    setValidation((v) => ({ status: "checking", last: resultOf(v) }));
    const mine = ++seq.current;
    const t = setTimeout(() => {
      const { nodes, lanes } = toPayload(state);
      api.validateNetwork({ name: state.name || "x", nodes, lanes }).then(
        (result) => { if (mine === seq.current) setValidation({ status: "ok", result }); },
        (e: Error) => { if (mine === seq.current) setValidation({ status: "error", message: e.message }); },
      );
    }, VALIDATE_DELAY_MS);
    return () => clearTimeout(t);
    // validation depends on the structure, not on the name, description or canvas positions
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [structureKey]);

  const result = resultOf(validation);
  const checking = validation.status === "checking";
  const mode: "full" | "draft" | null = !result ? null : result.can_save ? "full" : result.can_save_draft ? "draft" : null;
  const nameOk = state.name.trim().length > 0;
  const canSave = !!mode && nameOk && !checking && !saving && (dirty || !server);
  const head = headline(validation);

  const save = async () => {
    setSaving(true); setSaveError("");
    try {
      const body = toPayload(state, mode === "draft");
      const n = server ? await api.updateNetwork(server.id, body) : await api.createNetwork(body);
      setServer(n);
      dispatch({ type: "saved", network: n });
      setSavedAt(new Date().toLocaleTimeString());
      if (!server) {                                               // a new network gets its own address
        shell.setDirty(false);
        shell.notify(`“${n.name}” saved${n.ready ? "." : " as a draft."}`);
        window.location.hash = href.network(n.id);
      }
    } catch (e) {
      setSaveError(e instanceof ApiError ? e.message : String(e));
    } finally { setSaving(false); }
  };

  const duplicate = async () => {
    if (!server) return;
    setSaving(true); setSaveError("");
    try {
      const copy = await api.createNetwork({ ...toPayload(fromNetwork(server), true), name: `Copy of ${server.name}` });
      shell.notify(`Created “${copy.name}”.`);
      shell.go(href.network(copy.id));
    } catch (e) { setSaveError((e as Error).message); } finally { setSaving(false); }
  };

  const openDelete = () => {
    setDialog("delete"); setFresh(null); setFreshError("");
    api.network(server!.id).then(setFresh, (e: Error) => setFreshError(e.message));          // counts may have changed since this page loaded
  };
  const confirmDelete = async () => {
    setDeleting(true);
    try {
      const out = await api.deleteNetwork(server!.id);
      shell.setDirty(false);
      if (out.outcome === "archived") {
        shell.notify(`“${out.network.name}” has simulation history, so it was archived instead of deleted. Its ${out.network.run_count} run${out.network.run_count === 1 ? "" : "s"} remain available.`);
        shell.go(href.network(out.network.id));
      } else {
        shell.notify(`“${server!.name}” was deleted.`);
        shell.go(href.networks());
      }
    } catch (e) { setDialog(null); setSaveError((e as Error).message); } finally { setDeleting(false); }
  };

  const showIssue = (i: Issue) => {
    if (i.node) dispatch({ type: "select", selection: { kind: "node", key: i.node } });
    else if (i.lane) dispatch({ type: "select", selection: { kind: "lane", id: `${i.lane[0]}>${i.lane[1]}` } });
  };
  const allIssues = result?.issues ?? [];
  const sel = state.selected;
  const selNode = sel?.kind === "node" ? state.nodes.find((n) => n.key === sel.key) : undefined;
  const add = (t: NodeType, at?: { x: number; y: number }) => { setJustAdded(true); dispatch({ type: "addNode", nodeType: t, at }); };
  /** One deletion path for the forms and the canvas: a node that has connections is confirmed first. */
  const requestDelete = (req: { nodes: string[]; lanes: string[] }) => {
    // React Flow also lists the edges attached to a selected node; those go with the node (after confirmation), not before it.
    const attached = (id: string) => req.nodes.some((k) => lanesTouching(state, k).some((l) => `${l.source}>${l.target}` === id));
    for (const id of req.lanes.filter((l) => !attached(l))) dispatch({ type: "disconnect", id });
    const [first, ...more] = req.nodes;
    if (first === undefined) return;
    if (more.length === 0 && lanesTouching(state, first).length === 0) dispatch({ type: "deleteNode", key: first });
    else setDeleteKey(first);                                              // the canvas allows one selected node at a time
  };
  const delTouching = deleteKey ? lanesTouching(state, deleteKey) : [];
  const delNode = deleteKey ? state.nodes.find((n) => n.key === deleteKey) : undefined;
  const sideOpen = state.selected !== null;
  const stateLabel = !server ? "Not saved yet" : dirty ? "Unsaved changes" : savedAt ? `Saved at ${savedAt}` : `Saved ${fmtDate(server.updated_at)}`;
  const runs = fresh?.run_count ?? server?.run_count ?? 0;

  return (
    <>
      <p className="crumbs"><a {...shell.linkProps(href.networks())}>← Networks</a></p>
      <section className="card" aria-labelledby="designer-h">
        <div className="row">
          <h2 id="designer-h">{server ? "Edit network" : "New network"}</h2>
          <span className={`badge ${dirty || !server ? "unsaved" : "ok"}`}>{stateLabel}</span>
          <span className={`badge ${head.tone}`}>{head.text}</span>
        </div>
        <div className="form">
          <TextField label="Network name" value={state.name} onChange={(v) => dispatch({ type: "setName", name: v })} error={nameOk ? null : "A network needs a name"} />
          <div className="field">
            <label htmlFor="net-desc">Description (optional)</label>
            <input id="net-desc" type="text" value={state.description} onChange={(e) => dispatch({ type: "setDescription", description: e.target.value })} />
          </div>
        </div>
        {saveError && <p className="error" role="alert">{saveError} <button className="ghost" onClick={() => setSaveError("")} aria-label="Dismiss error">✕</button></p>}
        <div className="row">
          <button className="primary" onClick={save} disabled={!canSave}>
            {saving ? "Saving…" : mode === "draft" ? "Save as draft" : server ? "Save changes" : "Save network"}
          </button>
          {mode === "draft" && <span className="muted small">Incomplete networks can be saved as drafts but cannot be simulated.</span>}
          {!mode && !checking && state.nodes.length > 0 && <span className="muted small">Fix the errors listed under “Must be fixed before saving” to save.</span>}
          {state.nodes.length === 0 && <span className="muted small">Add at least one node to save.</span>}
          {server && <button onClick={duplicate} disabled={saving || dirty} title={dirty ? "Save your changes first" : undefined}>Duplicate</button>}
          {server && server.ready && !dirty && <a className="btn" {...shell.linkProps(href.simulate(server.id))}>Open in Simulate</a>}
          {server && <button className="danger-outline" onClick={openDelete}>Delete network…</button>}
        </div>
        {server && server.run_count > 0 && (
          <p className="muted small">This network has {server.run_count} simulation run{server.run_count === 1 ? "" : "s"}. Editing it never changes them: each run keeps the network exactly as it ran.</p>
        )}
      </section>

      <div className="tabs" role="tablist" aria-label="Editor view"
        onKeyDown={(e) => { if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); changeView(view === "forms" ? "canvas" : "forms"); document.getElementById(view === "forms" ? "tab-canvas" : "tab-forms")?.focus(); } }}>
        {(["forms", "canvas"] as const).map((v) => (
          <button key={v} id={`tab-${v}`} role="tab" aria-selected={view === v} aria-controls={`panel-${v}`} tabIndex={view === v ? 0 : -1}
            className={view === v ? "tab active" : "tab"} onClick={() => changeView(v)}>{v === "forms" ? "Forms" : "Canvas"}</button>
        ))}
      </div>

      {view === "forms" && <div id="panel-forms" role="tabpanel" aria-labelledby="tab-forms">
      <div className="designer-grid">
        <div className="stack">
          <section className="card" aria-labelledby="nodes-h">
            <h2 id="nodes-h">Nodes <span className="count">{state.nodes.length}</span></h2>
            <div className="palette" role="group" aria-label="Add a node">
              {TIERS.map((t) => <button key={t} onClick={() => add(t)} aria-label={`Add ${TYPE_LABEL[t]}`}>＋ {TYPE_LABEL[t]}</button>)}
            </div>
            {state.nodes.length === 0 ? (
              <div className="empty">
                <h3>An empty network</h3>
                <p className="muted">Start by adding a <b>Supplier</b>, then the tiers that stock and sell its goods. A runnable network needs at least one supplier and a retailer with demand.</p>
              </div>
            ) : (
              <ul className="nodelist">
                {TIERS.flatMap((t) => state.nodes.filter((n) => n.type === t)).concat(state.nodes.filter((n) => !isNodeType(n.type))).map((n) => {
                  const mine = allIssues.filter((i) => i.node === n.key);
                  const errs = mine.filter((i) => i.severity === "error").length;
                  return (
                    <li key={n.key}>
                      <button aria-pressed={state.selected?.kind === "node" && state.selected.key === n.key} className="nodebtn"
                        onClick={() => dispatch({ type: "select", selection: { kind: "node", key: n.key } })}>
                        <b>{n.key}</b> {n.name} <span className="muted">· {isNodeType(n.type) ? TYPE_LABEL[n.type] : n.type}</span>
                        {mine.length > 0 && <span className={errs ? "dot err" : "dot warn"} title={`${mine.length} problem${mine.length === 1 ? "" : "s"}`}> {errs ? `${errs} error${errs === 1 ? "" : "s"}` : `${mine.length} warning${mine.length === 1 ? "" : "s"}`}</span>}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
            {selNode
              ? <NodeEditor key={selNode.key} node={selNode} state={state} dispatch={dispatch} issues={allIssues.filter((i) => i.node === selNode.key)} focusName={justAdded} onDelete={(k) => requestDelete({ nodes: [k], lanes: [] })} />
              : state.nodes.length > 0 && <p className="muted">Select a node to edit it.</p>}
          </section>
          <LanesPanel state={state} dispatch={dispatch} issues={allIssues} />
        </div>

        <div className="stack">
          <IssuesPanel validation={validation} onShow={showIssue} />
          {state.nodes.length > 0 && (
            <section className="card" aria-labelledby="preview-h">
              <h2 id="preview-h">Preview</h2>
              <Graph nodes={state.nodes.filter((n) => isNodeType(n.type))} lanes={state.lanes} selected={state.selected?.kind === "node" ? state.selected.key : null}
                onSelect={(k) => dispatch({ type: "select", selection: k ? { kind: "node", key: k } : null })} />
              <p className="muted small">Arrows point in the direction goods flow.</p>
            </section>
          )}
        </div>
      </div>
      </div>}

      {view === "canvas" && (
        <div id="panel-canvas" role="tabpanel" aria-labelledby="tab-canvas">
          <div className="canvas-grid">
            <section className="card canvas-card" aria-label="Visual editor">
              <Suspense fallback={<p className="muted" role="status">Loading the canvas…</p>}>
                <Canvas state={state} dispatch={dispatch} issues={allIssues} onRequestDelete={requestDelete} onAdd={add} />
              </Suspense>
            </section>
            <aside className={`card canvas-side${sideOpen ? " open" : ""}`} aria-label="Details of the selection">
              <div className="row drawer-head">
                <h2>Details</h2>
                <button className="ghost drawer-close" onClick={() => dispatch({ type: "select", selection: null })}>Close details</button>
              </div>
              {selNode && <NodeEditor key={selNode.key} node={selNode} state={state} dispatch={dispatch} issues={allIssues.filter((i) => i.node === selNode.key)} focusName={false}
                onDelete={(k) => requestDelete({ nodes: [k], lanes: [] })} />}
              {sel?.kind === "lane" && <LaneEditor state={state} id={sel.id} dispatch={dispatch} issues={allIssues} />}
              {!sel && <p className="muted">Select a node or a connection on the canvas to edit it here. The Forms view shows the same network as lists.</p>}
            </aside>
          </div>
          <IssuesPanel validation={validation} onShow={showIssue} />
        </div>
      )}

      {deleteKey && delNode && (
        <ConfirmDialog title={`Delete ${deleteKey}?`} confirmLabel={`Delete ${deleteKey} and ${delTouching.length} connection${delTouching.length === 1 ? "" : "s"}`} danger
          onConfirm={() => { const k = deleteKey; setDeleteKey(null); dispatch({ type: "deleteNode", key: k }); }} onCancel={() => setDeleteKey(null)}>
          <p>Deleting <b>{delNode.name}</b> also removes these connections:</p>
          <ul>{delTouching.map((l) => <li key={`${l.source}>${l.target}`}>{l.source} → {l.target}</li>)}</ul>
          <p className="muted">Nothing is saved until you press Save, and runs that already exist are not affected.</p>
        </ConfirmDialog>
      )}

      {dialog === "delete" && server && (
        <ConfirmDialog title={runs > 0 ? `Archive “${server.name}”?` : `Delete “${server.name}”?`} danger busy={deleting}
          confirmLabel={runs > 0 ? "Archive network" : "Delete network"} confirmDisabled={!fresh && !freshError}
          onConfirm={confirmDelete} onCancel={() => setDialog(null)}>
          {!fresh && !freshError && <p className="muted" role="status">Checking this network’s history…</p>}
          {freshError && <p className="field-error" role="alert">Could not check the network’s history ({freshError}). If it has runs it will be archived rather than deleted.</p>}
          {fresh && fresh.run_count > 0 && (
            <>
              <p>This network has <b>{fresh.run_count} simulation run{fresh.run_count === 1 ? "" : "s"}</b> in {fresh.scenario_count} scenario{fresh.scenario_count === 1 ? "" : "s"}.
                Runs are never deleted with a network, so it will be <b>archived instead of deleted</b>:</p>
              <ul>
                <li>It disappears from your Networks list and is kept under Archived networks.</li>
                <li>It becomes read-only: it cannot be edited or simulated again.</li>
                <li>Every run, event feed, decision trace and comparison stays available, unchanged.</li>
                <li>Archiving cannot be undone in this version, and there is no permanent delete.</li>
              </ul>
            </>
          )}
          {fresh && fresh.run_count === 0 && (
            <p>This network has no simulation history, so it will be <b>permanently deleted</b>{fresh.scenario_count > 0 ? `, together with its ${fresh.scenario_count} unused scenario${fresh.scenario_count === 1 ? "" : "s"}` : ""}. This cannot be undone.</p>
          )}
          {dirty && <p className="muted">Your unsaved changes to this network will be discarded.</p>}
        </ConfirmDialog>
      )}
    </>
  );
}
