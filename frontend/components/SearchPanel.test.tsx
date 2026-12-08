import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type SearchResponse, type SearchResult, searchRepository } from "@/lib/api";
import SearchPanel, { SEARCH_DEBOUNCE_MS } from "./SearchPanel";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  searchRepository: vi.fn(),
}));

const search = vi.mocked(searchRepository);

const SIGNER: SearchResult = {
  id: 11,
  kind: "class",
  name: "Signer",
  path: "src/itsdangerous/signer.py",
  file_node_id: 3,
  start_line: 76,
  end_line: 266,
};
const SIGNER_FILE: SearchResult = {
  id: 3,
  kind: "file",
  name: "signer.py",
  path: "src/itsdangerous/signer.py",
  file_node_id: 3,
  start_line: 1,
  end_line: 266,
};

function response(query: string, results: SearchResult[], truncated = false): SearchResponse {
  return { query, results, truncated };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function setup() {
  const onSelect = vi.fn();
  render(<SearchPanel repositoryId={42} onSelect={onSelect} />);
  const input = screen.getByLabelText("Search files, classes, and functions");
  const type = (value: string) => fireEvent.change(input, { target: { value } });
  return { onSelect, input, type };
}

beforeEach(() => {
  search.mockReset();
});

afterEach(() => {
  cleanup();
});

describe("SearchPanel", () => {
  it("shows a hint and makes no request until something is typed", async () => {
    const { type } = setup();
    expect(screen.getByText(/Match by name, path/)).toBeTruthy();

    type("   ");
    await new Promise((r) => setTimeout(r, SEARCH_DEBOUNCE_MS + 50));
    expect(search).not.toHaveBeenCalled();
  });

  it("debounces typing into one request and renders results", async () => {
    search.mockResolvedValue(response("Signer", [SIGNER, SIGNER_FILE]));
    const { type } = setup();

    type("S");
    type("Sig");
    type("Signer");
    expect(screen.getByRole("status").textContent).toBe("Searching…");

    const list = await screen.findByRole("list", { name: "Search results" });
    expect(search).toHaveBeenCalledTimes(1);
    expect(search).toHaveBeenCalledWith(42, "Signer", expect.any(AbortSignal));

    const items = within(list).getAllByRole("button");
    expect(items.map((b) => b.textContent)).toEqual([
      "classSignersrc/itsdangerous/signer.py:76",
      "filesigner.pysrc/itsdangerous/signer.py",
    ]);
  });

  it("calls onSelect with the clicked result and marks it active", async () => {
    search.mockResolvedValue(response("Signer", [SIGNER, SIGNER_FILE]));
    const { type, onSelect } = setup();
    type("Signer");

    const button = (await screen.findAllByRole("button"))[0];
    fireEvent.click(button);
    expect(onSelect).toHaveBeenCalledWith(SIGNER);
    expect(button.className).toMatch(/active/);
  });

  it("shows an empty state when nothing matches", async () => {
    search.mockResolvedValue(response("zzz", []));
    const { type } = setup();
    type("zzz");

    expect((await screen.findByText(/No matches/)).textContent).toBe("No matches for “zzz”.");
  });

  it("shows the API error message", async () => {
    search.mockRejectedValue(new ApiError(409, "Repository is not ready yet (status: parsing)."));
    const { type } = setup();
    type("Signer");

    expect((await screen.findByRole("alert")).textContent).toBe("Repository is not ready yet (status: parsing).");
  });

  it("tells the user when results are truncated", async () => {
    search.mockResolvedValue(response("e", [SIGNER], true));
    const { type } = setup();
    type("e");

    expect(await screen.findByText(/Showing the first 1 matches/)).toBeTruthy();
  });

  it("ignores a slow response for an older query", async () => {
    const slow = deferred<SearchResponse>();
    search.mockImplementationOnce(() => slow.promise);
    search.mockResolvedValueOnce(response("signer.py", [SIGNER_FILE]));
    const { type } = setup();

    type("Signer");
    await waitFor(() => expect(search).toHaveBeenCalledTimes(1));
    const firstSignal = search.mock.calls[0][2]!;

    type("signer.py");
    await waitFor(() => expect(search).toHaveBeenCalledTimes(2));
    expect(firstSignal.aborted).toBe(true);
    const list = await screen.findByRole("list", { name: "Search results" });

    slow.resolve(response("Signer", [SIGNER])); // arrives late; must not replace the newer results
    await new Promise((r) => setTimeout(r, 20));
    expect(within(list).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "filesigner.pysrc/itsdangerous/signer.py",
    ]);
  });

  it("clears the query on Escape", async () => {
    search.mockResolvedValue(response("Signer", [SIGNER]));
    const { type, input } = setup();
    type("Signer");
    await screen.findByRole("list", { name: "Search results" });

    fireEvent.keyDown(input, { key: "Escape" });
    expect((input as HTMLInputElement).value).toBe("");
    expect(screen.queryByRole("list", { name: "Search results" })).toBeNull();
    expect(screen.getByText(/Match by name, path/)).toBeTruthy();
  });
});
