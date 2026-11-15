/**
 * A light stand-in for @xyflow/react in jsdom (which has no layout, so the real library cannot measure nodes or draw edges).
 * It renders nodes/edges as plain elements and records the props the canvas passes, so tests can call the same callbacks
 * React Flow would (onNodesChange, onConnect, onBeforeDelete ...). The real library's behaviour is covered by Playwright.
 */
import { vi } from "vitest";

export const rf: { props: any; fitView: ReturnType<typeof vi.fn> } = { props: null, fitView: vi.fn() };

export function mockModule(actual: Record<string, unknown>) {
  return {
    ...actual,
    ReactFlow: (props: any) => {
      rf.props = props;
      return (
        <div data-testid="rf">
          {props.nodes.map((n: any) => <button key={n.id} data-testid={`node-${n.id}`} data-selected={String(!!n.selected)} data-x={n.position.x} data-y={n.position.y} aria-label={n.ariaLabel}>{n.data.node.name}</button>)}
          {props.edges.map((e: any) => <span key={e.id} data-testid={`edge-${e.id}`} data-selected={String(!!e.selected)} data-problem={String(!!e.data.problem)}>{e.ariaLabel}</span>)}
          {props.children}
        </div>
      );
    },
    ReactFlowProvider: ({ children }: any) => <>{children}</>,
    useReactFlow: () => ({ screenToFlowPosition: (p: { x: number; y: number }) => p, fitView: rf.fitView }),
    Background: () => null, Controls: () => null, MiniMap: () => <div data-testid="minimap" />,
    Handle: ({ type }: { type: string }) => <span data-testid={`handle-${type}`} />,
    EdgeLabelRenderer: ({ children }: any) => <div data-testid="edge-labels">{children}</div>,
    BaseEdge: (p: any) => <path data-testid="edge-path" className={p.className} data-marker={p.markerEnd ? "arrow" : ""} />,
    getBezierPath: () => ["M0,0 L1,1", 5, 5],
  };
}
