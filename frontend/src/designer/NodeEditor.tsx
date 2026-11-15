import { Dispatch, useEffect, useRef, useState } from "react";
import type { Issue, NodeT } from "../api";
import { Action, renameProblem } from "../designerReducer";
import { isNodeType, TYPE_LABEL } from "../network";
import { fieldsFor, POSITION_FIELD } from "../nodeFields";
import { NumberField, TextField } from "./fields";

export default function NodeEditor({ node, state, dispatch, issues, focusName, onDelete }: {
  node: NodeT; state: Parameters<typeof renameProblem>[0]; dispatch: Dispatch<Action>;
  issues: Issue[]; focusName: boolean;
  /** Deleting is the designer's job (it confirms when connections would be removed too). */
  onDelete: (key: string) => void;
}) {
  const [key, setKey] = useState(node.key);
  const nameRef = useRef<HTMLInputElement>(null);
  useEffect(() => { setKey(node.key); }, [node.key]);
  useEffect(() => { if (focusName) nameRef.current?.focus(); }, [focusName, node.key]);

  const keyProblem = renameProblem(state, node.key, key);
  const commitKey = () => { if (!keyProblem && key !== node.key) dispatch({ type: "renameKey", key: node.key, newKey: key }); };
  const fields = fieldsFor(node.type);
  const basic = fields.filter((f) => !f.advanced), advanced = fields.filter((f) => f.advanced);
  const set = (field: string) => (v: number | null) => dispatch({ type: "updateNode", key: node.key, patch: { [field]: v } });
  const label = isNodeType(node.type) ? TYPE_LABEL[node.type] : node.type;

  return (
    <div className="node-editor" role="group" aria-labelledby="node-h">
      <h3 id="node-h">{node.key} · {label}</h3>
      {issues.length > 0 && (
        <ul className="inline-issues" aria-label={`Problems with ${node.key}`}>
          {issues.map((i, k) => <li key={k} className={i.severity}>{i.severity === "error" ? "Error" : "Warning"}: {i.message}</li>)}
        </ul>
      )}
      <div className="form">
        <TextField label="Name" value={node.name} inputRef={nameRef} onChange={(v) => dispatch({ type: "updateNode", key: node.key, patch: { name: v } })}
          error={node.name.trim() ? null : "Give the node a name"} />
        <TextField label="Key (used in lanes, events and traces)" value={key} onChange={setKey} error={keyProblem} hint="Short, unique, e.g. S1"
          />
      </div>
      {key !== node.key && !keyProblem && <button className="small" onClick={commitKey}>Rename key to {key}</button>}
      <p className="muted small">Type: {label}. A node’s type cannot be changed; delete it and add a new one instead.</p>
      <div className="form">
        {basic.map((f) => <NumberField key={`${node.key}:${f.key}`} def={f} scope={f.scope} value={node[f.key] ?? f.default} onCommit={set(f.key)} />)}
      </div>
      {advanced.length > 0 && (
        <details>
          <summary>Advanced ({advanced.length})</summary>
          <div className="form">
            {advanced.map((f) => <NumberField key={`${node.key}:${f.key}`} def={f} scope={f.scope} value={node[f.key] === undefined ? f.default : node[f.key]} onCommit={set(f.key)} />)}
          </div>
        </details>
      )}
      <details>
        <summary>Canvas position</summary>
        <div className="form">
          {(["x", "y"] as const).map((axis) => (
            <NumberField key={`${node.key}:${axis}`} def={POSITION_FIELD(axis)} value={typeof node[axis] === "number" ? node[axis] : null}
              onCommit={(v) => v !== null && dispatch({ type: "moveNode", key: node.key, x: axis === "x" ? v : (node.x as number) ?? 0, y: axis === "y" ? v : (node.y as number) ?? 0 })} />
          ))}
        </div>
      </details>
      <div className="row">
        <button className="danger" onClick={() => onDelete(node.key)}>Delete {node.key}</button>
      </div>
    </div>
  );
}
