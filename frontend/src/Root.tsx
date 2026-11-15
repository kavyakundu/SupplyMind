import { createContext, lazy, ReactNode, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import App from "./App";
import ConfirmDialog from "./ConfirmDialog";
import { href, parseHash, Route, sameRoute } from "./router";

/** What pages can ask of the shell: guard unsaved work, move to another page, show a one-line confirmation. */
export interface Shell {
  setDirty: (dirty: boolean) => void;
  go: (hash: string) => void;
  notify: (message: string) => void;
  /** Link click handler honouring the unsaved-changes prompt. */
  linkProps: (hash: string) => { href: string; onClick: (e: React.MouseEvent) => void };
}
const ShellContext = createContext<Shell | null>(null);
export const useShell = (): Shell => {
  const s = useContext(ShellContext);
  if (!s) throw new Error("useShell must be used inside <Root>");
  return s;
};

// The designer pages are loaded on demand (kept out of the first bundle).
const Pages = {
  Networks: lazy(() => import("./designer/pages").then((m) => ({ default: m.NetworksPage }))),
  Archived: lazy(() => import("./designer/pages").then((m) => ({ default: m.ArchivedPage }))),
  Network: lazy(() => import("./designer/pages").then((m) => ({ default: m.NetworkPage }))),
  Run: lazy(() => import("./designer/pages").then((m) => ({ default: m.RunPage }))),
};

const NAV: { label: string; hash: string; active: (r: Route) => boolean }[] = [
  { label: "Simulate", hash: href.simulate(), active: (r) => r.name === "simulate" || r.name === "run" },
  { label: "Networks", hash: href.networks(), active: (r) => r.name === "networks" || r.name === "network" || r.name === "network-new" },
  { label: "Archived", hash: href.archived(), active: (r) => r.name === "archived" },
];

export default function Root() {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash));
  const dirty = useRef(false);
  const [epoch, setEpoch] = useState(0);            // bumped to reload the current page (e.g. after archiving the network being edited)
  const current = useRef(window.location.hash);
  const [pending, setPending] = useState<string | null>(null);
  // A message set just before navigating survives that one navigation (e.g. "saved" shown on the next page), then goes.
  const [flash, setFlash] = useState<{ msg: string; fresh: boolean } | null>(null);

  const setDirty = useCallback((d: boolean) => { dirty.current = d; }, []);
  const go = useCallback((hash: string) => {
    if (hash === window.location.hash) { if (!dirty.current) setEpoch((e) => e + 1); return; }
    if (dirty.current) { setPending(hash); return; }
    // The same page under a different address (e.g. "#/networks/5?view=canvas" -> "#/networks/5") must still be reloaded:
    // the page it shows may be stale (a network that has just been archived is a different page).
    if (sameRoute(parseHash(hash), parseHash(window.location.hash))) setEpoch((e) => e + 1);
    window.location.hash = hash;
  }, []);

  // Back/forward/typed URLs: if work would be lost, put the old URL back and ask first.
  useEffect(() => {
    const onChange = () => {
      const next = window.location.hash;
      if (next === current.current) return;
      if (dirty.current) {
        window.location.replace(current.current || "#/");
        setPending(next);
        return;
      }
      current.current = next;
      setFlash((f) => (f && f.fresh ? { ...f, fresh: false } : null));
      setRoute(parseHash(next));
    };
    const onUnload = (e: BeforeUnloadEvent) => { if (dirty.current) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("hashchange", onChange);
    window.addEventListener("beforeunload", onUnload);
    return () => { window.removeEventListener("hashchange", onChange); window.removeEventListener("beforeunload", onUnload); };
  }, []);

  const shell = useMemo<Shell>(() => ({
    setDirty, go, notify: (msg) => setFlash({ msg, fresh: true }),
    linkProps: (hash) => ({ href: hash, onClick: (e) => { if (dirty.current) { e.preventDefault(); setPending(hash); } } }),
  }), [setDirty, go]);

  const leave = () => {
    const target = pending!;
    dirty.current = false;
    setPending(null);
    window.location.hash = target;
  };

  let page: ReactNode;
  switch (route.name) {
    case "simulate": page = <App key={`sim-${route.networkId ?? ""}`} shell networkId={route.networkId} />; break;
    case "networks": page = <Pages.Networks />; break;
    case "archived": page = <Pages.Archived />; break;
    case "network-new": page = <Pages.Network key={`new-${epoch}`} id={null} />; break;
    case "network": page = <Pages.Network key={`${route.id}-${epoch}`} id={route.id} />; break;
    case "run": page = <Pages.Run key={`${route.id}-${epoch}`} id={route.id} />; break;
    default: page = (
      <section className="card"><h2>Page not found</h2><p className="muted">There is no page at <code>{route.hash}</code>.</p>
        <a href={href.networks()}>Go to Networks</a></section>
    );
  }

  return (
    <ShellContext.Provider value={shell}>
      <main className="app">
        <header className="topbar">
          <div className="brand"><h1>SupplyMind</h1><span className="sub">Multi-agent supply chain simulation</span></div>
          <nav aria-label="Main">
            {NAV.map((n) => (
              <a key={n.hash} {...shell.linkProps(n.hash)} aria-current={n.active(route) ? "page" : undefined} className={n.active(route) ? "navlink active" : "navlink"}>{n.label}</a>
            ))}
          </nav>
        </header>
        {flash && <div className="flash" role="status">{flash.msg} <button className="ghost" onClick={() => setFlash(null)} aria-label="Dismiss message">✕</button></div>}
        <Suspense fallback={<section className="card"><p className="muted" role="status">Loading…</p></section>}>{page}</Suspense>
      </main>
      {pending && (
        <ConfirmDialog title="Leave without saving?" confirmLabel="Discard changes and leave" cancelLabel="Stay and keep editing" danger
          onConfirm={leave} onCancel={() => setPending(null)}>
          <p>You have unsaved changes to this network. If you leave now they will be lost.</p>
        </ConfirmDialog>
      )}
    </ShellContext.Provider>
  );
}
