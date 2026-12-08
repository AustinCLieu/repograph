import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Graph, Repository } from "@/lib/api";
import Sidebar from "./Sidebar";

const REPO: Repository = {
  id: 1,
  github_url: "https://github.com/pallets/itsdangerous",
  owner: "pallets",
  name: "itsdangerous",
  commit_hash: "672971d66a2ef9f85151e53283113f33d642dabd",
  status: "ready",
  files_parsed: 1,
  files_total: 1,
  error: null,
};
const GRAPH: Graph = { nodes: [], edges: [] };

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Sidebar", () => {
  it("disables search and ask until a repository is analyzed", () => {
    render(<Sidebar repo={null} graph={null} onSearchSelect={vi.fn()} onSourceSelect={vi.fn()} />);
    expect((screen.getByPlaceholderText("Analyze a repository to search") as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByPlaceholderText("Analyze a repository to ask questions") as HTMLTextAreaElement).disabled).toBe(
      true,
    );
  });

  it("renders search and ask for a ready repository without React key warnings", () => {
    // Regression: both panels were keyed by repo.id, a duplicate sibling key.
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<Sidebar repo={REPO} graph={GRAPH} onSearchSelect={vi.fn()} onSourceSelect={vi.fn()} />);

    expect(screen.getByLabelText("Search files, classes, and functions")).toBeTruthy();
    expect(screen.getByLabelText("Question about this codebase")).toBeTruthy();
    const keyWarnings = consoleError.mock.calls.filter((args) => String(args[0]).includes("same key"));
    expect(keyWarnings).toEqual([]);
  });
});
