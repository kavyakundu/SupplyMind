import { KeyboardEvent, useId } from "react";
import { LaneT, NodeT } from "./api";
import { TIERS } from "./network";

export const COLORS: Record<string, string> = {
  supplier: "#8b5cf6", manufacturer: "#0ea5e9", warehouse: "#14b8a6", distributor: "#f59e0b", retailer: "#ec4899",
};

interface Props {
  nodes: NodeT[];
  lanes: LaneT[];
  inventory?: Record<string, number>;
  down?: Set<string>;
  selected?: string | null;
  onSelect?: (key: string | null) => void;
}

export default function Graph({ nodes, lanes, inventory, down, selected, onSelect }: Props) {
  const W = 900, H = 340, colW = W / TIERS.length;
  const pos: Record<string, { x: number; y: number }> = {};
  TIERS.forEach((t, ti) => {
    const group = nodes.filter((n) => n.type === t);
    group.forEach((n, i) => {
      pos[n.key] = { x: colW * ti + colW / 2, y: ((i + 1) * H) / (group.length + 1) };
    });
  });
  const uid = useId();
  const descs: JSX.Element[] = [];
  const toggle = (key: string) => onSelect?.(selected === key ? null : key);
  const onKey = (e: KeyboardEvent, key: string) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(key); }
  };
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="graph" role="group" aria-label="Supply chain network">
      <defs>
        <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
          <path d="M0,0 L10,5 L0,10 z" fill="#94a3b8" />
        </marker>
      </defs>
      {lanes.map((l, i) => {
        const a = pos[l.source], b = pos[l.target];
        if (!a || !b) return null;
        return <line key={i} x1={a.x + 34} y1={a.y} x2={b.x - 34} y2={b.y} stroke="#94a3b8" strokeWidth={1.5} markerEnd="url(#arrow)" />;
      })}
      {nodes.map((n) => {
        const p = pos[n.key];
        if (!p) return null;                       // unknown node type: not drawable, but must not crash the page
        const isDown = down?.has(n.key);
        const inv = inventory?.[n.key];
        const low = inv !== undefined && n.type === "retailer" && inv === 0;
        const interactive = !!onSelect;
        const sub = isDown ? "DOWN" : inv !== undefined ? `inv ${inv}` : n.type.slice(0, 5);
        const desc = `${n.name}, ${n.type}${isDown ? ", supplier down" : inv !== undefined ? `, ${inv} units on hand` : ""}`;
        const base = `${uid}-${n.key}`;
        // The accessible NAME is the visible text ("S1 inv 42") so voice-control users can say what they see (WCAG 2.5.3);
        // the full description (name, type, stock, outage) is exposed as the accessible DESCRIPTION.
        descs.push(<desc key={n.key} id={`${base}-d`}>{desc}</desc>);          // kept outside the node: its text is not "visible text"
        const a11y = { "aria-labelledby": `${base}-k ${base}-s`, "aria-describedby": `${base}-d` };
        return (
          <g key={n.key} transform={`translate(${p.x},${p.y})`} className={interactive ? "gnode" : undefined}
            style={{ cursor: interactive ? "pointer" : "default" }}
            {...(interactive ? {
              role: "button", tabIndex: 0, "aria-pressed": selected === n.key, ...a11y,
              onClick: () => toggle(n.key), onKeyDown: (e: KeyboardEvent) => onKey(e, n.key),
            } : { role: "img", ...a11y })}>
            <rect x={-34} y={-22} width={68} height={44} rx={8} fill={COLORS[n.type]} opacity={isDown ? 0.35 : 1}
              stroke={selected === n.key ? "#111827" : low || isDown ? "#dc2626" : "none"} strokeWidth={3} />
            <text id={`${base}-k`} textAnchor="middle" y={-4} fill="#fff" fontSize={13} fontWeight={700}>{n.key}</text>{" "}
            <text id={`${base}-s`} textAnchor="middle" y={13} fill="#fff" fontSize={11}>{sub}</text>
          </g>
        );
      })}
      {descs}
    </svg>
  );
}
