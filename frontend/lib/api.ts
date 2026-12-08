// Typed client for the RepoGraph backend. All backend calls go through this file.
// Keep these types in sync with backend/app/schemas/.

import {
  mockAskRepository,
  mockGetGraph,
  mockGetRepository,
  mockImportRepository,
  mockSearchRepository,
} from "./mocks";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");
export const USE_MOCKS = process.env.NEXT_PUBLIC_USE_MOCKS === "true";

export type RepositoryStatus = "pending" | "parsing" | "ready" | "failed";

export interface ImportRepositoryResponse {
  id: number;
  status: string;
}

export interface Repository {
  id: number;
  github_url: string;
  owner: string;
  name: string;
  commit_hash: string;
  status: RepositoryStatus;
  files_parsed: number;
  files_total: number;
  error: string | null;
}

export interface GraphSymbol {
  id: number;
  kind: "class" | "function";
  name: string;
  start_line: number;
  end_line: number;
}

export interface GraphNode {
  id: number;
  kind: "file";
  name: string;
  path: string;
  symbols: GraphSymbol[];
}

export interface GraphEdge {
  id: number;
  source: number;
  target: number;
  kind: "imports";
  confidence: "exact";
}

export interface Graph {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface SearchResult {
  /** The matching node (file, class, or function). */
  id: number;
  kind: "file" | "class" | "function";
  /** Files: file name. Symbols: "name" or "Class.method". */
  name: string;
  /** Path of the file the node lives in. */
  path: string;
  /** Id of that file's graph node, used to select it in the graph. */
  file_node_id: number;
  start_line: number;
  end_line: number;
}

/** Must match backend MAX_QUESTION_LENGTH (backend/app/schemas/ask.py). */
export const MAX_QUESTION_LENGTH = 1000;

export interface SourceReference {
  /** Excerpt id the answer cites, e.g. "S1". */
  id: string;
  node_id: number;
  /** Graph node of the file, used to select it in the graph. */
  file_node_id: number;
  kind: "file" | "class" | "function";
  name: string;
  path: string;
  start_line: number;
  end_line: number;
  /** GitHub permalink at the analyzed commit. */
  url: string;
  /** The answer cites this excerpt. */
  cited: boolean;
}

export interface AskResponse {
  question: string;
  /** Plain text with [S#] markers that refer to `sources`. */
  answer: string;
  /** False when the retrieved code was not enough to answer. */
  answerable: boolean;
  /** Every excerpt the model was shown, in order; cited ones are flagged. */
  sources: SourceReference[];
  model: string;
}

export interface SearchResponse {
  query: string;
  results: SearchResult[];
  /** More matches exist than were returned. */
  truncated: boolean;
}

/** Error thrown for non-2xx responses; `message` is the backend's `detail` when present. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
    });
  } catch (err) {
    // A caller-cancelled request (AbortController) is not a connectivity problem; let it propagate.
    if (init?.signal?.aborted) throw err;
    throw new ApiError(0, `Could not reach the API at ${API_URL}. Is the backend running?`);
  }

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body: unknown = await res.json();
      if (body && typeof body === "object" && "detail" in body) {
        const d = (body as { detail: unknown }).detail;
        // FastAPI validation errors return `detail` as a list of objects.
        detail = typeof d === "string" ? d : JSON.stringify(d);
      }
    } catch {
      // Non-JSON error body; keep the generic message.
    }
    throw new ApiError(res.status, detail);
  }

  return (await res.json()) as T;
}

export function importRepository(url: string): Promise<ImportRepositoryResponse> {
  if (USE_MOCKS) return mockImportRepository(url);
  return request<ImportRepositoryResponse>("/api/repositories", {
    method: "POST",
    body: JSON.stringify({ github_url: url }),
  });
}

export function getRepository(id: number): Promise<Repository> {
  if (USE_MOCKS) return mockGetRepository(id);
  return request<Repository>(`/api/repositories/${id}`);
}

export function getGraph(id: number): Promise<Graph> {
  if (USE_MOCKS) return mockGetGraph(id);
  return request<Graph>(`/api/repositories/${id}/graph`);
}

export function searchRepository(id: number, query: string, signal?: AbortSignal): Promise<SearchResponse> {
  if (USE_MOCKS) return mockSearchRepository(id, query);
  const params = new URLSearchParams({ q: query });
  return request<SearchResponse>(`/api/repositories/${id}/search?${params}`, { signal });
}

export function askRepository(id: number, question: string, signal?: AbortSignal): Promise<AskResponse> {
  if (USE_MOCKS) return mockAskRepository(id, question);
  return request<AskResponse>(`/api/repositories/${id}/ask`, {
    method: "POST",
    body: JSON.stringify({ question }),
    signal,
  });
}
