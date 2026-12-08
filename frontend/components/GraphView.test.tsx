import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { Graph } from "@/lib/api";
import GraphView from "./GraphView";

// React Flow needs a few browser APIs that jsdom lacks.
beforeAll(() => {
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
  class DOMMatrixStub {
    m22 = 1;
  }
  vi.stubGlobal("DOMMatrixReadOnly", DOMMatrixStub);
});

afterEach(() => cleanup());

// a.py -> b.py -> c.py -> d.py, e.py -> b.py
const NAMES = ["a", "b", "c", "d", "e"];
const GRAPH: Graph = {
  nodes: NAMES.map((n, i) => ({ id: i + 1, kind: "file", name: `${n}.py`, path: `pkg/${n}.py`, symbols: [] })),
  edges: [
    [1, 2],
    [2, 3],
    [3, 4],
    [5, 2],
  ].map(([source, target], i) => ({ id: i + 1, source, target, kind: "imports", confidence: "exact" })),
} as Graph;

/** Ids of rendered nodes; React Flow does not render hidden ones. */
function visibleFiles(): string[] {
  return [...document.querySelectorAll(".react-flow__node")]
    .map((el) => el.getAttribute("data-id")!)
    .sort();
}

/** Node position from React Flow's `translate(x px, y px)` transform. */
function position(id: string): { x: number; y: number } {
  const el = document.querySelector<HTMLElement>(`.react-flow__node[data-id="${id}"]`)!;
  const [, x, y] = el.style.transform.match(/translate\(([-\d.]+)px, ?([-\d.]+)px\)/)!;
  return { x: Number(x), y: Number(y) };
}

function renderGraph(selectedId: number | null, onSelect = vi.fn()) {
  const ui = (id: number | null) => (
    <div style={{ width: 1000, height: 600 }}>
      <GraphView graph={GRAPH} selectedId={id} onSelect={onSelect} />
    </div>
  );
  const result = render(ui(selectedId));
  return { ...result, onSelect, select: (id: number | null) => result.rerender(ui(id)) };
}

describe("GraphView focus mode", () => {
  it("is disabled until a file is selected", () => {
    renderGraph(null);
    const button = screen.getByRole("button", { name: "Focus on selection" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(visibleFiles()).toEqual(["1", "2", "3", "4", "5"]);
  });

  it("shows only the selected file and its direct imports and importers, then restores all files", () => {
    renderGraph(2);
    const fullLayout = Object.fromEntries(["1", "2", "3", "4", "5"].map((id) => [id, position(id)]));
    fireEvent.click(screen.getByRole("button", { name: "Focus on selection" }));

    const toggle = screen.getByRole("button", { name: "Show all files" });
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("status").textContent).toBe("1 import · imported by 2");
    expect(visibleFiles()).toEqual(["1", "2", "3", "5"]);
    // Compact layout: importers (a, e) left of b, which stays put, and its import (c) to the right.
    expect(position("2")).toEqual(fullLayout["2"]);
    expect(position("1").x).toBeLessThan(position("2").x);
    expect(position("5").x).toBe(position("1").x);
    expect(position("3").x).toBeGreaterThan(position("2").x);

    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Focus on selection" }).getAttribute("aria-pressed")).toBe("false");
    expect(visibleFiles()).toEqual(["1", "2", "3", "4", "5"]);
    for (const id of visibleFiles()) expect(position(id)).toEqual(fullLayout[id]);
  });

  it("follows the selection while focused and turns off when the selection is cleared", () => {
    const { select } = renderGraph(2);
    fireEvent.click(screen.getByRole("button", { name: "Focus on selection" }));

    act(() => select(4));
    expect(visibleFiles()).toEqual(["3", "4"]);
    expect(screen.getByRole("status").textContent).toBe("0 imports · imported by 1");

    act(() => select(null));
    expect(visibleFiles()).toEqual(["1", "2", "3", "4", "5"]);
    expect((screen.getByRole("button", { name: "Focus on selection" }) as HTMLButtonElement).disabled).toBe(true);

    // Selecting again does not silently re-enter focus mode.
    act(() => select(2));
    expect(visibleFiles()).toEqual(["1", "2", "3", "4", "5"]);
  });

  it("still reports node clicks to the parent while focused", () => {
    const { onSelect } = renderGraph(2);
    fireEvent.click(screen.getByRole("button", { name: "Focus on selection" }));
    fireEvent.click(screen.getByText("c.py"));
    expect(onSelect).toHaveBeenCalledWith(3);
  });
});

describe("GraphView edge handles", () => {
  it("gives every file node the forward and reverse handles that edge routing attaches to", () => {
    renderGraph(2);
    fireEvent.click(screen.getByRole("button", { name: "Focus on selection" }));
    for (const id of visibleFiles()) {
      const node = document.querySelector(`.react-flow__node[data-id="${id}"]`)!;
      const handles = [...node.querySelectorAll(".react-flow__handle")].map((h) => {
        const side = ["left", "right"].find((s) => h.classList.contains(`react-flow__handle-${s}`));
        const type = h.classList.contains("source") ? "source" : "target";
        return `${h.getAttribute("data-handleid")}:${type}:${side}`;
      });
      expect(handles.sort()).toEqual(["in-right:target:right", "in:target:left", "out-left:source:left", "out:source:right"]);
    }
  });
});
