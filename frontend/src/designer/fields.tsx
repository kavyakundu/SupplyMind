import { useEffect, useId, useRef, useState } from "react";
import { FieldDef, fieldProblem, Scope, SCOPE_BADGE } from "../nodeFields";

const show = (v: number | null) => (v === null || v === undefined ? "" : String(v));

/**
 * A numeric form field. It keeps what the user typed, explains a bad value right under the field, and only passes
 * VALID values to `onCommit` (so the designer state never holds a half-typed number). The backend still validates everything.
 */
export function NumberField({ def, value, onCommit, scope, disabled, srContext, compact }: {
  def: FieldDef; value: number | null | undefined; onCommit: (v: number | null) => void; scope?: Scope; disabled?: boolean;
  /** Extra words for screen readers only, e.g. which lane this field belongs to. */
  srContext?: string;
  /** Table cells: show the help text only when there is a problem. */
  compact?: boolean;
}) {
  const id = useId();
  const [text, setText] = useState(show(value ?? null));
  const last = useRef(value ?? null);
  useEffect(() => {                                       // follow outside changes only (not our own typing)
    if ((value ?? null) !== last.current) { last.current = value ?? null; setText(show(value ?? null)); }
  }, [value]);
  const parsed = text.trim() === "" ? null : Number(text);
  const problem = fieldProblem(def, parsed);
  const change = (t: string) => {
    setText(t);
    const v = t.trim() === "" ? null : Number(t);
    if (!fieldProblem(def, v)) { last.current = v; onCommit(v); }
  };
  const badge = scope ? SCOPE_BADGE[scope] : null;
  return (
    <div className="field">
      <label htmlFor={id} className={compact ? "sr-only" : undefined}>{def.label}{def.unit ? ` (${def.unit})` : ""}{srContext && <span className="sr-only"> {srContext}</span>}{badge && <span className="scope"> · {badge}</span>}</label>
      <input id={id} type="number" inputMode="decimal" value={text} min={def.min} max={def.max} step={def.step} disabled={disabled}
        aria-invalid={problem ? true : undefined} aria-describedby={`${id}-h`} onChange={(e) => change(e.target.value)} />
      <small id={`${id}-h`} className={problem ? "field-error" : "hint"}>{problem ?? (compact ? "" : def.help)}</small>
    </div>
  );
}

export function TextField({ label, value, onChange, error, hint, disabled, inputRef }: {
  label: string; value: string; onChange: (v: string) => void; error?: string | null; hint?: string; disabled?: boolean;
  inputRef?: React.Ref<HTMLInputElement>;
}) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input id={id} ref={inputRef} type="text" value={value} disabled={disabled} aria-invalid={error ? true : undefined}
        aria-describedby={`${id}-h`} onChange={(e) => onChange(e.target.value)} />
      <small id={`${id}-h`} className={error ? "field-error" : "hint"}>{error ?? hint ?? ""}</small>
    </div>
  );
}
