/** Hash routing (no router dependency; works with the static dev server and needs no server-side fallback). */
import { useEffect, useState } from "react";

export type Route =
  | { name: "simulate"; networkId: number | null }
  | { name: "networks" }
  | { name: "archived" }
  | { name: "network-new" }
  | { name: "network"; id: number }
  | { name: "run"; id: number }
  | { name: "not-found"; hash: string };

const id = (s: string | undefined): number | null => (s && /^\d+$/.test(s) ? Number(s) : null);

export function parseHash(hash: string): Route {
  const path = hash.replace(/^#\/?/, "").split("?")[0].replace(/\/+$/, "");
  const [a, b, ...rest] = path.split("/");
  if (rest.length) return { name: "not-found", hash };
  if (a === "" || a === undefined) return { name: "simulate", networkId: null };
  if (a === "simulate") return b === undefined ? { name: "simulate", networkId: null } : id(b) !== null ? { name: "simulate", networkId: id(b) } : { name: "not-found", hash };
  if (a === "networks") {
    if (b === undefined) return { name: "networks" };
    if (b === "archived") return { name: "archived" };
    if (b === "new") return { name: "network-new" };
    return id(b) !== null ? { name: "network", id: id(b)! } : { name: "not-found", hash };
  }
  if (a === "runs" && id(b) !== null) return { name: "run", id: id(b)! };
  return { name: "not-found", hash };
}

export const href = {
  simulate: (networkId?: number) => (networkId == null ? "#/simulate" : `#/simulate/${networkId}`),
  networks: () => "#/networks",
  archived: () => "#/networks/archived",
  newNetwork: () => "#/networks/new",
  network: (id: number) => `#/networks/${id}`,
  run: (id: number) => `#/runs/${id}`,
};

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash));
  useEffect(() => {
    const on = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

/** Same page? (used to decide whether leaving needs the unsaved-changes prompt) */
export const sameRoute = (a: Route, b: Route) => JSON.stringify(a) === JSON.stringify(b);
