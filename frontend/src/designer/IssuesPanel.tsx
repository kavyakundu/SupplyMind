import type { Issue, ValidateResult } from "../api";

export type Validation =
  | { status: "empty" }
  | { status: "checking"; last?: ValidateResult }
  | { status: "ok"; result: ValidateResult }
  | { status: "error"; message: string };

const GROUPS: { id: string; title: string; hint: string; pick: (i: Issue) => boolean }[] = [
  { id: "structure", title: "Must be fixed before saving", hint: "The network is not valid as drawn.", pick: (i) => i.severity === "error" && i.stage === "structure" },
  { id: "completeness", title: "Incomplete", hint: "Allowed in a draft, but the network cannot be simulated until fixed.", pick: (i) => i.severity === "error" && i.stage === "completeness" },
  { id: "readiness", title: "Needed before it can run", hint: "Saved networks can be missing these; simulation needs them.", pick: (i) => i.severity === "error" && i.stage === "readiness" },
  { id: "warnings", title: "Warnings", hint: "Worth a look; they do not block saving or running.", pick: (i) => i.severity === "warning" },
];

/** The result object the panel summarises (the last good one while a new check is running). */
export const resultOf = (v: Validation): ValidateResult | undefined => (v.status === "ok" ? v.result : v.status === "checking" ? v.last : undefined);

export function headline(v: Validation): { tone: "ok" | "draft" | "bad" | "idle"; text: string } {
  if (v.status === "empty") return { tone: "idle", text: "Add a node to begin." };
  if (v.status === "error") return { tone: "bad", text: "Validation unavailable." };
  const r = resultOf(v);
  if (!r) return { tone: "idle", text: "Checking…" };
  const stale = v.status === "checking" ? " (checking changes…)" : "";
  if (r.ready) return { tone: "ok", text: `Ready to simulate${stale}` };
  if (!r.can_save_draft) return { tone: "bad", text: `Cannot be saved yet — fix the errors below${stale}` };
  if (!r.can_save) return { tone: "draft", text: `Draft — can be saved as a draft, cannot be simulated yet${stale}` };
  return { tone: "draft", text: `Valid, but not ready to simulate${stale}` };
}

export default function IssuesPanel({ validation, onShow }: { validation: Validation; onShow: (i: Issue) => void }) {
  const h = headline(validation);
  const r = resultOf(validation);
  return (
    <section className="card issues" aria-labelledby="issues-h">
      <h2 id="issues-h">Validation</h2>
      <p className={`status-line ${h.tone}`} role="status">{h.text}</p>
      {validation.status === "error" && <p className="error" role="alert">Could not validate: {validation.message}</p>}
      {r && r.issues.length === 0 && <p className="muted">No problems found.</p>}
      {r && GROUPS.map((g) => {
        const list = r.issues.filter(g.pick);
        if (!list.length) return null;
        return (
          <div key={g.id} className={`issue-group ${g.id}`}>
            <h3>{g.title} <span className="count">{list.length}</span></h3>
            <p className="muted small">{g.hint}</p>
            <ul>
              {list.map((i, k) => (
                <li key={`${i.code}-${k}`}>
                  <span>{i.message}</span>
                  {(i.node || i.lane) && <button className="ghost link" onClick={() => onShow(i)}>Show {i.node ?? `${i.lane![0]} → ${i.lane![1]}`}</button>}
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </section>
  );
}
