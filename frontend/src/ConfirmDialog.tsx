import { ReactNode, useEffect, useRef } from "react";

interface Props {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  /** Destructive-styled confirm button. */
  danger?: boolean;
  busy?: boolean;
  /** Disable the confirm button (e.g. while details are still loading). */
  confirmDisabled?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** Modal confirmation: focus starts on the safe (cancel) button, Escape cancels, Tab stays inside, focus returns on close. */
export default function ConfirmDialog({ title, children, confirmLabel, cancelLabel = "Cancel", danger, busy, confirmDisabled, onConfirm, onCancel }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    cancelRef.current?.focus();
    return () => before?.focus?.();
  }, []);
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); if (!busy) onCancel(); return; }
    if (e.key !== "Tab" || !box.current) return;
    const f = [...box.current.querySelectorAll<HTMLElement>("button:not(:disabled), a[href]")];
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  return (
    <div className="backdrop" onKeyDown={onKeyDown}>
      <div className="dialog" role="alertdialog" aria-modal="true" aria-labelledby="dlg-title" aria-describedby="dlg-body" ref={box}>
        <h2 id="dlg-title">{title}</h2>
        <div id="dlg-body" className="dlg-body">{children}</div>
        <div className="row dlg-actions">
          <button ref={cancelRef} onClick={onCancel} disabled={busy}>{cancelLabel}</button>
          <button className={danger ? "danger" : "primary"} onClick={onConfirm} disabled={busy || confirmDisabled}>{busy ? "Working…" : confirmLabel}</button>
        </div>
      </div>
    </div>
  );
}
