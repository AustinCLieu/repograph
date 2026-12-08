"use client";

import dagre from "@dagrejs/dagre";
import {
  Background,
  Controls,
  type Edge,
  Handle,
  MarkerType,
  MiniMap,
  type Node,
  type NodeChange,
  type NodeProps,
  Panel,
  Position,
  ReactFlow,
  type Viewport,
  applyNodeChanges,
  useReactFlow,
  useStore,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Graph, GraphNode } from "@/lib/api";
import { HANDLE, edgeHandles, focusLayout, panIntoView } from "@/lib/graph";
import styles from "./GraphView.module.css";

const NODE_WIDTH = 240;
const NODE_HEIGHT = 58;

type FileNodeData = { file: GraphNode };
type FileFlowNode = Node<FileNodeData, "file">;

function FileNode({ data, selected }: NodeProps<FileFlowNode>) {
  const { file } = data;
  return (
    <div className={`${styles.card} ${selected ? styles.selected : ""}`} title={file.path}>
      {/* Forward edges: out on the right, in on the left. Reverse edges (target drawn to the left,
          i.e. import cycles) use the lower pair, so both directions of a cycle stay visible. */}
      <Handle id={HANDLE.in} type="target" position={Position.Left} className={styles.handle} />
      <Handle id={HANDLE.outLeft} type="source" position={Position.Left} className={styles.reverseHandle} />
      <div className={styles.name}>{file.name}</div>
      <div className={styles.path}>{file.path}</div>
      <Handle id={HANDLE.out} type="source" position={Position.Right} className={styles.handle} />
      <Handle id={HANDLE.inRight} type="target" position={Position.Right} className={styles.reverseHandle} />
    </div>
  );
}

const nodeTypes = { file: FileNode };

/** Left-to-right dagre layout. Returns top-left positions as React Flow expects. */
function layoutGraph(graph: Graph): FileFlowNode[] {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "LR", nodesep: 24, ranksep: 90, marginx: 20, marginy: 20 });
  g.setDefaultEdgeLabel(() => ({}));

  for (const node of graph.nodes) {
    g.setNode(String(node.id), { width: NODE_WIDTH, height: NODE_HEIGHT });
  }
  for (const edge of graph.edges) {
    g.setEdge(String(edge.source), String(edge.target));
  }
  dagre.layout(g);

  return graph.nodes.map((file) => {
    const { x, y } = g.node(String(file.id));
    return {
      id: String(file.id),
      type: "file",
      position: { x: x - NODE_WIDTH / 2, y: y - NODE_HEIGHT / 2 },
      data: { file },
      width: NODE_WIDTH,
      height: NODE_HEIGHT,
    };
  });
}

/** Request to pan/zoom to a node. Pass a new object each time, even for the same node. */
export interface FocusRequest {
  nodeId: number;
}

interface ViewportControllerProps {
  focus: FocusRequest | null;
  selectedKey: string | null;
  /** Node ids shown in focus mode (sorted), or null when focus mode is off. */
  focusIds: string[] | null;
}

/**
 * Moves the viewport; must render inside <ReactFlow>.
 * - Search/Ask requests pan to the node (or fit its neighborhood in focus mode).
 * - Entering focus mode fits the neighborhood; leaving it restores the previous pan/zoom.
 * - When the canvas resizes (e.g. the details panel opens), the selected node is nudged back into view.
 */
function ViewportController({ focus, selectedKey, focusIds }: ViewportControllerProps) {
  const { fitView, getNode, getViewport, setViewport } = useReactFlow();
  const width = useStore((s) => s.width);
  const height = useStore((s) => s.height);

  const selectedRef = useRef(selectedKey);
  const focusIdsRef = useRef(focusIds);
  const savedViewport = useRef<Viewport | null>(null);
  useEffect(() => {
    selectedRef.current = selectedKey;
    focusIdsRef.current = focusIds;
  });

  // Wait a frame before fitting so layout changes from the same update (panel opening, nodes
  // hiding) have reached React Flow first.
  const fitSoon = useCallback(
    (ids: string[], padding: number) => {
      const frame = requestAnimationFrame(() => {
        void fitView({ nodes: ids.map((id) => ({ id })), duration: 400, maxZoom: 1, padding });
      });
      return () => cancelAnimationFrame(frame);
    },
    [fitView],
  );

  useEffect(() => {
    if (!focus) return;
    const ids = focusIdsRef.current;
    return ids ? fitSoon(ids, 0.25) : fitSoon([String(focus.nodeId)], 0.6);
  }, [focus, fitSoon]);

  const focusKey = focusIds?.join(",") ?? null;
  useEffect(() => {
    if (focusKey !== null) {
      savedViewport.current ??= getViewport();
      return fitSoon(focusKey.split(","), 0.25);
    }
    if (savedViewport.current) {
      void setViewport(savedViewport.current, { duration: 300 });
      savedViewport.current = null;
    }
  }, [focusKey, fitSoon, getViewport, setViewport]);

  useEffect(() => {
    const key = selectedRef.current;
    const node = key === null ? undefined : getNode(key);
    if (!node) return;
    const rect = {
      x: node.position.x,
      y: node.position.y,
      width: node.width ?? NODE_WIDTH,
      height: node.height ?? NODE_HEIGHT,
    };
    const next = panIntoView(rect, getViewport(), width, height);
    if (next) void setViewport(next, { duration: 250 });
  }, [width, height, getNode, getViewport, setViewport]);

  return null;
}

interface GraphViewProps {
  graph: Graph;
  selectedId: number | null;
  onSelect: (id: number | null) => void;
  focus?: FocusRequest | null;
}

/**
 * File-level import graph. Remount (via `key`) when a different repository's graph is loaded,
 * so the layout is recomputed.
 */
export default function GraphView({ graph, selectedId, onSelect, focus = null }: GraphViewProps) {
  // Positions live in state so users can drag cards; selection is owned by the parent.
  const [nodes, setNodes] = useState<FileFlowNode[]>(() => layoutGraph(graph));

  const onNodesChange = useCallback((changes: NodeChange<FileFlowNode>[]) => {
    setNodes((nds) => applyNodeChanges(changes.filter((c) => c.type !== "select"), nds));
  }, []);

  const selectedKey = selectedId === null ? null : String(selectedId);

  // Focus mode: only the selected file and its direct imports/importers, in a compact
  // importers -> file -> imports layout. It turns off when the selection is cleared (adjusting
  // state during render, as React recommends over an effect).
  const [focusMode, setFocusMode] = useState(false);
  if (focusMode && selectedId === null) setFocusMode(false);
  const anchor = focusMode ? nodes.find((n) => n.id === selectedKey)?.position : undefined;
  const focusPositions = useMemo(
    () =>
      selectedId !== null && anchor
        ? focusLayout(graph, selectedId, anchor, { width: NODE_WIDTH, height: NODE_HEIGHT })
        : null,
    [graph, selectedId, anchor],
  );
  const focusIds = useMemo(
    () => (focusPositions ? [...focusPositions.keys()].sort((a, b) => a - b).map(String) : null),
    [focusPositions],
  );

  const displayNodes = useMemo(
    () =>
      nodes.map((n) => {
        const selected = n.id === selectedKey;
        if (focusPositions) {
          // Focus positions are display-only; dragging is off so the full layout is untouched.
          const position = focusPositions.get(Number(n.id));
          return position
            ? { ...n, selected, position, draggable: false, hidden: false }
            : { ...n, selected, hidden: true };
        }
        return n.selected === selected && !n.hidden ? n : { ...n, selected, hidden: false };
      }),
    [nodes, selectedKey, focusPositions],
  );

  // Where each node is drawn right now (focus layout, full layout, or where the user dragged it).
  const drawnAt = useMemo(() => new Map(displayNodes.map((n) => [n.id, n.position])), [displayNodes]);

  const edges = useMemo<Edge[]>(
    () =>
      graph.edges.map((e) => {
        const source = String(e.source);
        const target = String(e.target);
        const from = drawnAt.get(source);
        const to = drawnAt.get(target);
        // Attach each edge on the sides of its nodes that face each other.
        const route = from && to ? edgeHandles(from, to) : null;
        const highlighted = selectedKey !== null && (source === selectedKey || target === selectedKey);
        // In focus mode, only edges to/from the selected file are shown.
        const hidden = focusPositions !== null && !highlighted;
        const color = highlighted ? "var(--accent)" : "#9aa3af";
        return {
          id: String(e.id),
          source,
          target,
          sourceHandle: route?.sourceHandle ?? HANDLE.out,
          targetHandle: route?.targetHandle ?? HANDLE.in,
          // Alpha only has `exact` import edges (solid). `resolved` edges will be dashed later.
          style: {
            stroke: color,
            strokeWidth: highlighted ? 2 : 1.25,
            strokeDasharray: e.confidence === "exact" ? undefined : "5 4",
          },
          markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
          zIndex: highlighted ? 1 : 0,
          hidden,
        };
      }),
    [graph.edges, selectedKey, focusPositions, drawnAt],
  );

  const dependencies = selectedId === null ? 0 : graph.edges.filter((e) => e.source === selectedId).length;
  const dependents = selectedId === null ? 0 : graph.edges.filter((e) => e.target === selectedId).length;

  return (
    <div className={styles.container}>
      <ReactFlow
        nodes={displayNodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onNodeClick={(_, node) => onSelect(Number(node.id))}
        onPaneClick={() => onSelect(null)}
        nodesConnectable={false}
        edgesFocusable={false}
        fitView
        fitViewOptions={{ padding: 0.15 }}
        minZoom={0.1}
      >
        <Background gap={20} color="#e3e6eb" />
        <Controls showInteractive={false} />
        <MiniMap pannable zoomable nodeColor={(n) => (n.id === selectedKey ? "#2563eb" : "#cbd2db")} />
        <Panel position="top-left" className={styles.toolbar}>
          <button
            type="button"
            className={styles.focusButton}
            aria-pressed={focusPositions !== null}
            disabled={selectedId === null}
            title={selectedId === null ? "Select a file to focus on it" : undefined}
            onClick={() => setFocusMode((on) => !on)}
          >
            {focusPositions ? "Show all files" : "Focus on selection"}
          </button>
          {focusPositions && (
            <span className={styles.focusSummary} role="status">
              {dependencies} {dependencies === 1 ? "import" : "imports"} · imported by {dependents}
            </span>
          )}
        </Panel>
        <ViewportController focus={focus} selectedKey={selectedKey} focusIds={focusIds} />
      </ReactFlow>
    </div>
  );
}
