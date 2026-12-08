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
  Position,
  ReactFlow,
  applyNodeChanges,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { Graph, GraphNode } from "@/lib/api";
import styles from "./GraphView.module.css";

const NODE_WIDTH = 240;
const NODE_HEIGHT = 58;

type FileNodeData = { file: GraphNode };
type FileFlowNode = Node<FileNodeData, "file">;

function FileNode({ data, selected }: NodeProps<FileFlowNode>) {
  const { file } = data;
  return (
    <div className={`${styles.card} ${selected ? styles.selected : ""}`} title={file.path}>
      <Handle type="target" position={Position.Left} className={styles.handle} />
      <div className={styles.name}>{file.name}</div>
      <div className={styles.path}>{file.path}</div>
      <Handle type="source" position={Position.Right} className={styles.handle} />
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

/** Must render inside <ReactFlow> to use its viewport API. */
function FocusController({ focus }: { focus: FocusRequest | null }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    if (!focus) return;
    // Wait a frame so a details panel opening in the same update has resized the canvas first.
    const frame = requestAnimationFrame(() => {
      void fitView({ nodes: [{ id: String(focus.nodeId) }], duration: 400, maxZoom: 1, padding: 0.6 });
    });
    return () => cancelAnimationFrame(frame);
  }, [focus, fitView]);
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

  const displayNodes = useMemo(
    () => nodes.map((n) => (n.selected === (n.id === selectedKey) ? n : { ...n, selected: n.id === selectedKey })),
    [nodes, selectedKey],
  );

  const edges = useMemo<Edge[]>(
    () =>
      graph.edges.map((e) => {
        const source = String(e.source);
        const target = String(e.target);
        const highlighted = selectedKey !== null && (source === selectedKey || target === selectedKey);
        const color = highlighted ? "var(--accent)" : "#9aa3af";
        return {
          id: String(e.id),
          source,
          target,
          // Alpha only has `exact` import edges (solid). `resolved` edges will be dashed later.
          style: {
            stroke: color,
            strokeWidth: highlighted ? 2 : 1.25,
            strokeDasharray: e.confidence === "exact" ? undefined : "5 4",
          },
          markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
          zIndex: highlighted ? 1 : 0,
        };
      }),
    [graph.edges, selectedKey],
  );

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
        <FocusController focus={focus} />
      </ReactFlow>
    </div>
  );
}
