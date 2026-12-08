import type { Graph } from "./api";

/** The node plus every file it imports (dependencies) and every file that imports it (dependents). */
export function neighborhood(graph: Graph, nodeId: number): Set<number> {
  const ids = new Set<number>([nodeId]);
  for (const edge of graph.edges) {
    if (edge.source === nodeId) ids.add(edge.target);
    if (edge.target === nodeId) ids.add(edge.source);
  }
  return ids;
}

export interface Viewport {
  x: number;
  y: number;
  zoom: number;
}

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Smallest pan (same zoom) that brings `rect` (flow coordinates) fully inside a `width`×`height`
 * canvas with `margin` px to spare. Returns null when it is already visible. If the rect is larger
 * than the canvas, its top-left corner is kept in view.
 */
export function panIntoView(
  rect: Rect,
  viewport: Viewport,
  width: number,
  height: number,
  margin = 24,
): Viewport | null {
  if (width <= 0 || height <= 0) return null;
  const shift = (start: number, size: number, extent: number) => {
    const end = start + size;
    if (start < margin) return margin - start;
    if (end > extent - margin) return Math.max(extent - margin - end, margin - start);
    return 0;
  };
  const { zoom } = viewport;
  const dx = shift(rect.x * zoom + viewport.x, rect.width * zoom, width);
  const dy = shift(rect.y * zoom + viewport.y, rect.height * zoom, height);
  if (dx === 0 && dy === 0) return null;
  return { x: viewport.x + dx, y: viewport.y + dy, zoom };
}

export interface Point {
  x: number;
  y: number;
}

/**
 * Compact layout for focus mode: files that import the selected one in a column on the left, the
 * selected file at `anchor` (top-left, so it stays where it was), and its imports on the right.
 * A file that is both (an import cycle) goes on the right. Columns are sorted by path.
 */
export function focusLayout(
  graph: Graph,
  nodeId: number,
  anchor: Point,
  size: { width: number; height: number },
  gap = { x: 110, y: 22 },
): Map<number, Point> {
  const paths = new Map(graph.nodes.map((n) => [n.id, n.path]));
  const byPath = (a: number, b: number) => (paths.get(a) ?? "").localeCompare(paths.get(b) ?? "");
  const imports = new Set<number>();
  const importers = new Set<number>();
  for (const edge of graph.edges) {
    if (edge.source === nodeId && edge.target !== nodeId) imports.add(edge.target);
    if (edge.target === nodeId && edge.source !== nodeId) importers.add(edge.source);
  }
  for (const id of imports) importers.delete(id);

  const positions = new Map<number, Point>([[nodeId, anchor]]);
  const column = (ids: Set<number>, x: number) => {
    const sorted = [...ids].sort(byPath);
    const step = size.height + gap.y;
    const top = anchor.y - ((sorted.length - 1) * step) / 2;
    sorted.forEach((id, i) => positions.set(id, { x, y: top + i * step }));
  };
  column(importers, anchor.x - size.width - gap.x);
  column(imports, anchor.x + size.width + gap.x);
  return positions;
}
