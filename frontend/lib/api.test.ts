import { afterEach, describe, expect, it, vi } from "vitest";
import { API_URL, ApiError, searchRepository } from "./api";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("searchRepository", () => {
  it("calls the search endpoint with an encoded query and returns the body", async () => {
    const body = { query: "a&b c", results: [], truncated: false };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, body));
    vi.stubGlobal("fetch", fetchMock);

    await expect(searchRepository(7, "a&b c")).resolves.toEqual(body);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe(`${API_URL}/api/repositories/7/search?q=a%26b+c`);
  });

  it("passes the abort signal through to fetch", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { query: "x", results: [], truncated: false }));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await searchRepository(1, "x", controller.signal);
    expect(fetchMock.mock.calls[0][1].signal).toBe(controller.signal);
  });

  it("throws ApiError with the backend's detail message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(409, { detail: "Repository is not ready yet." })));

    const err = await searchRepository(1, "x").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(409);
    expect((err as ApiError).message).toBe("Repository is not ready yet.");
  });

  it("reports an unreachable backend as a connectivity error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    const err = await searchRepository(1, "x").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(0);
    expect((err as ApiError).message).toMatch(/Could not reach the API/);
  });

  it("lets a caller-initiated abort propagate instead of reporting a connectivity error", async () => {
    const abortError = new DOMException("The operation was aborted.", "AbortError");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(abortError));
    const controller = new AbortController();
    controller.abort();

    await expect(searchRepository(1, "x", controller.signal)).rejects.toBe(abortError);
  });
});
