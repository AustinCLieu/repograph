import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type AskResponse, type SourceReference, askRepository } from "@/lib/api";
import AskPanel from "./AskPanel";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  askRepository: vi.fn(),
}));

const ask = vi.mocked(askRepository);

const UNSIGN: SourceReference = {
  id: "S1",
  node_id: 21,
  file_node_id: 3,
  kind: "function",
  name: "Signer.unsign",
  path: "src/itsdangerous/signer.py",
  start_line: 244,
  end_line: 256,
  url: "https://github.com/pallets/itsdangerous/blob/abc123/src/itsdangerous/signer.py#L244-L256",
  cited: true,
};
const EXC: SourceReference = {
  ...UNSIGN,
  id: "S2",
  node_id: 30,
  file_node_id: 5,
  kind: "class",
  name: "BadSignature",
  path: "src/itsdangerous/exc.py",
  start_line: 22,
  end_line: 33,
  url: "https://github.com/pallets/itsdangerous/blob/abc123/src/itsdangerous/exc.py#L22-L33",
  cited: false,
};

function response(overrides: Partial<AskResponse> = {}): AskResponse {
  return {
    question: "What does unsign do?",
    answer: "`Signer.unsign` raises `BadSignature` when the signature doesn't match [S1].",
    answerable: true,
    sources: [UNSIGN, EXC],
    model: "gemini-3.5-flash-lite",
    ...overrides,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function setup() {
  const onSelectSource = vi.fn();
  render(<AskPanel repositoryId={7} onSelectSource={onSelectSource} />);
  const input = screen.getByLabelText("Question about this codebase") as HTMLTextAreaElement;
  const button = screen.getByRole("button", { name: "Ask" });
  const typeQuestion = (value: string) => fireEvent.change(input, { target: { value } });
  return { onSelectSource, input, button, typeQuestion };
}

beforeEach(() => {
  ask.mockReset();
});

afterEach(() => {
  cleanup();
});

describe("AskPanel", () => {
  it("starts with a hint and a disabled button until the question is long enough", () => {
    const { button, typeQuestion } = setup();
    expect(screen.getByText(/cite the exact lines/)).toBeTruthy();
    expect((button as HTMLButtonElement).disabled).toBe(true);
    typeQuestion("  hi ");
    expect((button as HTMLButtonElement).disabled).toBe(true);
    typeQuestion("What does unsign do?");
    expect((button as HTMLButtonElement).disabled).toBe(false);
  });

  it("shows loading, then the answer with clickable citations and sources", async () => {
    const pending = deferred<AskResponse>();
    ask.mockReturnValue(pending.promise);
    const { button, input, typeQuestion, onSelectSource } = setup();

    typeQuestion("  What does unsign do?  ");
    fireEvent.click(button);
    expect(ask).toHaveBeenCalledWith(7, "What does unsign do?", expect.any(AbortSignal));
    expect(screen.getByRole("status").textContent).toMatch(/Reading the relevant code/);
    expect(input.disabled).toBe(true);
    expect(screen.getByRole("button", { name: "Asking…" })).toBeTruthy();

    pending.resolve(response());
    const answer = await screen.findByLabelText("Answer");
    expect(within(answer).getByText("What does unsign do?")).toBeTruthy();
    // Rendered as inline code in the answer and again in the sources list.
    const codes = within(answer).getAllByText("Signer.unsign");
    expect(codes.map((c) => c.tagName)).toEqual(["CODE", "CODE"]);
    expect(within(answer).getByText("Answered by gemini-3.5-flash-lite")).toBeTruthy();

    // Citation marker -> selects the source in the graph.
    const cite = within(answer).getByRole("button", { name: /Source 1: src\/itsdangerous\/signer.py lines 244-256/ });
    fireEvent.click(cite);
    expect(onSelectSource).toHaveBeenCalledWith(UNSIGN);

    // Cited source shown with location and a GitHub link; uncited ones are tucked away.
    const sources = within(answer).getAllByRole("list")[0];
    expect(sources.textContent).toContain("src/itsdangerous/signer.py:244-256");
    const link = within(answer).getByRole("link", { name: /Open src\/itsdangerous\/signer.py lines 244-256/ });
    expect(link.getAttribute("href")).toBe(UNSIGN.url);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(within(answer).getByText("Also searched 1 other excerpt")).toBeTruthy();
    expect(input.disabled).toBe(false);
  });

  it("flags unanswerable questions and answers with no citations", async () => {
    ask.mockResolvedValue(
      response({ answer: "The excerpts don't show any database code.", answerable: false, sources: [EXC] }),
    );
    const { button, typeQuestion } = setup();
    typeQuestion("Which database is used?");
    fireEvent.click(button);

    expect(await screen.findByRole("note")).toBeTruthy();
    expect(screen.getByText("No sources were cited.")).toBeTruthy();
  });

  it("shows the API error and lets the user retry", async () => {
    ask.mockRejectedValueOnce(
      new ApiError(503, "Ask is not configured on this server. Set GEMINI_API_KEY in .env and restart the API."),
    );
    ask.mockResolvedValueOnce(response());
    const { button, typeQuestion } = setup();
    typeQuestion("What does unsign do?");
    fireEvent.click(button);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Set GEMINI_API_KEY");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByLabelText("Answer")).toBeTruthy();
    expect(ask).toHaveBeenCalledTimes(2);
  });

  it("submits on Enter but not on Shift+Enter", () => {
    ask.mockReturnValue(new Promise(() => {}));
    const { input, typeQuestion } = setup();
    typeQuestion("What does unsign do?");
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    expect(ask).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Enter" });
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it("aborts the in-flight request when unmounted", () => {
    ask.mockReturnValue(new Promise(() => {}));
    const { button, typeQuestion } = setup();
    typeQuestion("What does unsign do?");
    fireEvent.click(button);
    const signal = ask.mock.calls[0][2]!;
    expect(signal.aborted).toBe(false);
    cleanup();
    expect(signal.aborted).toBe(true);
  });
});
