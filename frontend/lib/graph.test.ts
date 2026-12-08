import { describe, expect, it } from "vitest";
import type { Graph } from "./api";
import { HANDLE, edgeHandles, focusLayout, neighborhood, panIntoView } from "./graph";

function graph(edges: [number, number][]): Graph {
  const ids = [...new Set(edges.flat())];
  return {
    nodes: ids.map((id) => ({ id, kind: "file", name: `f${id}.py`, path: `f${id}.py`, symbols: [] })),
    edges: edges.map(([source, target], i) => ({ id: i + 1, source, target, kind: "imports", confidence: "exact" })),
  } as Graph;
}

describe("neighborhood", () => {
  it("includes the node, what it imports, and what imports it, but not two hops away", () => {
    // 1 -> 2 -> 3 -> 4, 5 -> 2
    const g = graph([
      [1, 2],
      [2, 3],
      [3, 4],
      [5, 2],
    ]);
    expect([...neighborhood(g, 2)].sort()).toEqual([1, 2, 3, 5]);
    expect([...neighborhood(g, 4)].sort()).toEqual([3, 4]);
  });

  it("is just the node when it has no edges", () => {
    expect([...neighborhood(graph([[1, 2]]), 9)]).toEqual([9]);
  });
});

describe("panIntoView", () => {
  const rect = { x: 0, y: 0, width: 240, height: 58 };

  it("does nothing when the node is fully visible", () => {
    expect(panIntoView(rect, { x: 100, y: 100, zoom: 1 }, 1000, 600)).toBeNull();
  });

  it("pans left just enough when the canvas shrinks under the node (details panel opens)", () => {
    // Node spans screen x 900..1140; canvas narrowed from 1200 to 880.
    expect(panIntoView(rect, { x: 900, y: 100, zoom: 1 }, 880, 600)).toEqual({ x: 616, y: 100, zoom: 1 });
  });

  it("accounts for zoom and keeps the zoom level", () => {
    // At zoom 0.5 the node is 120px wide at screen x -50.
    expect(panIntoView(rect, { x: -50, y: 10, zoom: 0.5 }, 800, 600)).toEqual({ x: 24, y: 24, zoom: 0.5 });
  });

  it("pans up when the node is below the canvas", () => {
    expect(panIntoView(rect, { x: 100, y: 590, zoom: 1 }, 800, 600)).toEqual({ x: 100, y: 518, zoom: 1 });
  });

  it("keeps the top-left corner visible when the node is larger than the canvas", () => {
    expect(panIntoView(rect, { x: 300, y: 50, zoom: 2 }, 200, 600)).toEqual({ x: 24, y: 50, zoom: 2 });
  });

  it("ignores a canvas with no size yet", () => {
    expect(panIntoView(rect, { x: 5000, y: 0, zoom: 1 }, 0, 0)).toBeNull();
  });
});

describe("focusLayout", () => {
  const size = { width: 100, height: 40 };
  const gap = { x: 50, y: 10 };

  it("puts importers left, the selected file at the anchor, and imports right, centered vertically", () => {
    // 1 -> 2, 5 -> 2, 2 -> 3, 3 -> 4 (4 is two hops away)
    const g = graph([
      [1, 2],
      [5, 2],
      [2, 3],
      [3, 4],
    ]);
    const pos = focusLayout(g, 2, { x: 0, y: 0 }, size, gap);
    expect(Object.fromEntries(pos)).toEqual({
      2: { x: 0, y: 0 },
      1: { x: -150, y: -25 },
      5: { x: -150, y: 25 },
      3: { x: 150, y: 0 },
    });
  });

  it("places a file in an import cycle once, on the imports side", () => {
    const g = graph([
      [1, 2],
      [2, 1],
    ]);
    expect(Object.fromEntries(focusLayout(g, 1, { x: 10, y: 20 }, size, gap))).toEqual({
      1: { x: 10, y: 20 },
      2: { x: 160, y: 20 },
    });
  });
});

describe("edgeHandles", () => {
  it("routes an edge to a target on the right out of the right side and into the left side", () => {
    expect(edgeHandles({ x: 0, y: 0 }, { x: 300, y: -80 })).toEqual({
      sourceHandle: HANDLE.out,
      targetHandle: HANDLE.in,
      reversed: false,
    });
  });

  it("routes an edge to a target on the left out of the left side and into the right side", () => {
    expect(edgeHandles({ x: 300, y: 0 }, { x: 0, y: 40 })).toEqual({
      sourceHandle: HANDLE.outLeft,
      targetHandle: HANDLE.inRight,
      reversed: true,
    });
  });

  it("keeps the default sides when both nodes are in the same column", () => {
    expect(edgeHandles({ x: 0, y: 0 }, { x: 0, y: 200 }).reversed).toBe(false);
  });
});

describe("focus mode edge routing (regression: cycle edges looped offscreen)", () => {
  const size = { width: 240, height: 58 };

  /** Where an edge starts and ends with the chosen handles: forward pair at mid-height on the right
   * (out) and left (in); reverse pair on the opposite sides. */
  function endpoints(from: { x: number; y: number }, to: { x: number; y: number }) {
    const route = edgeHandles(from, to);
    const start = route.reversed ? from.x : from.x + size.width;
    const end = route.reversed ? to.x + size.width : to.x;
    return { start, end, route };
  }

  it("draws every visible edge of a focused file in a cycle from its source toward its target", () => {
    // 1 imports 2 and 2 imports 1 (cycle); 3 imports 1; 1 imports 4; 4 imports 1 (another cycle).
    const g = graph([
      [1, 2],
      [2, 1],
      [3, 1],
      [1, 4],
      [4, 1],
    ]);
    const pos = focusLayout(g, 1, { x: 500, y: 300 }, size);
    const incident = g.edges.filter((e) => e.source === 1 || e.target === 1);
    expect(incident).toHaveLength(5);
    for (const e of incident) {
      const { start, end, route } = endpoints(pos.get(e.source)!, pos.get(e.target)!);
      // Each edge's handles face each other: the curve goes straight across the gap between the
      // columns instead of leaving away from its target and swinging back around the layout.
      if (route.reversed) expect(end).toBeLessThan(start);
      else expect(end).toBeGreaterThan(start);
      // The gap the curve crosses is the column gap, never wider than the focused layout.
      expect(Math.abs(end - start)).toBeLessThanOrEqual(110);
    }
    // The cycle edges back into the selected file are the reversed ones.
    const reversed = incident.filter((e) => endpoints(pos.get(e.source)!, pos.get(e.target)!).route.reversed);
    expect(reversed.map((e) => [e.source, e.target])).toEqual([
      [2, 1],
      [4, 1],
    ]);
  });
});
