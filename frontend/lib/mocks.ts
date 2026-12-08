// Fake backend used when NEXT_PUBLIC_USE_MOCKS=true, so the UI works before the API exists.
// Shapes match lib/api.ts exactly.

import {
  ApiError,
  type Graph,
  type GraphEdge,
  type GraphNode,
  type GraphSymbol,
  type AskResponse,
  type ImportRepositoryResponse,
  type Repository,
  type SearchResponse,
  type SearchResult,
} from "./api";

const PENDING_MS = 1000;
const TOTAL_MS = 5000;
const LATENCY_MS = 150;

interface MockRepo {
  url: string;
  owner: string;
  name: string;
  startedAt: number;
  fail: boolean;
}

const repos = new Map<number, MockRepo>();
let nextId = 1;

const delay = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

const GITHUB_URL_RE = /^(?:https?:\/\/)?(?:www\.)?github\.com\/([\w.-]+)\/([\w.-]+?)(?:\.git)?\/?$/i;

export async function mockImportRepository(url: string): Promise<ImportRepositoryResponse> {
  await delay(LATENCY_MS);
  const match = GITHUB_URL_RE.exec(url.trim());
  if (!match) {
    throw new ApiError(422, "Not a valid GitHub repository URL. Expected https://github.com/owner/name.");
  }
  const id = nextId++;
  const owner = match[1].toLowerCase();
  const name = match[2].toLowerCase();
  // Any repo whose name contains "fail" simulates a worker failure, to exercise the error UI.
  repos.set(id, { url: url.trim(), owner, name, startedAt: Date.now(), fail: name.includes("fail") });
  return { id, status: "pending" };
}

export async function mockGetRepository(id: number): Promise<Repository> {
  await delay(LATENCY_MS);
  const repo = repos.get(id);
  if (!repo) throw new ApiError(404, `Repository ${id} not found.`);

  const filesTotal = MOCK_FILES.length;
  const elapsed = Date.now() - repo.startedAt;
  const base = {
    id,
    github_url: `https://github.com/${repo.owner}/${repo.name}`,
    owner: repo.owner,
    name: repo.name,
    commit_hash: "3f9c2a1d8e7b6c5a4f3e2d1c0b9a8f7e6d5c4b3a",
    files_total: filesTotal,
  };

  if (elapsed < PENDING_MS) {
    return { ...base, status: "pending", files_parsed: 0, files_total: 0, error: null };
  }
  if (elapsed < TOTAL_MS) {
    const fraction = (elapsed - PENDING_MS) / (TOTAL_MS - PENDING_MS);
    const parsed = Math.min(filesTotal, Math.floor(fraction * filesTotal));
    if (repo.fail && fraction > 0.5) {
      return { ...base, status: "failed", files_parsed: parsed, error: "Simulated parse failure (mock mode)." };
    }
    return { ...base, status: "parsing", files_parsed: parsed, error: null };
  }
  if (repo.fail) {
    return { ...base, status: "failed", files_parsed: filesTotal, error: "Simulated parse failure (mock mode)." };
  }
  return { ...base, status: "ready", files_parsed: filesTotal, error: null };
}

export async function mockGetGraph(id: number): Promise<Graph> {
  await delay(LATENCY_MS);
  if (!repos.has(id)) throw new ApiError(404, `Repository ${id} not found.`);
  return buildMockGraph();
}

/** Case-insensitive substring search over the mock graph (the real ranking lives in the backend). */
export async function mockSearchRepository(id: number, query: string): Promise<SearchResponse> {
  await delay(LATENCY_MS);
  if (!repos.has(id)) throw new ApiError(404, `Repository ${id} not found.`);
  const q = query.trim().toLowerCase();
  if (!q) return { query: "", results: [], truncated: false };

  const results: SearchResult[] = [];
  for (const file of buildMockGraph().nodes) {
    if (file.path.toLowerCase().includes(q)) {
      results.push({
        id: file.id,
        kind: "file",
        name: file.name,
        path: file.path,
        file_node_id: file.id,
        start_line: 1,
        end_line: 1,
      });
    }
    for (const s of file.symbols) {
      if (s.name.toLowerCase().includes(q)) {
        results.push({ ...s, path: file.path, file_node_id: file.id });
      }
    }
  }
  return { query: query.trim(), results: results.slice(0, 50), truncated: results.length > 50 };
}

/** Canned Ask answer citing the first two search hits, so the UI can be exercised without an LLM. */
export async function mockAskRepository(id: number, question: string): Promise<AskResponse> {
  await delay(LATENCY_MS * 4);
  if (!repos.has(id)) throw new ApiError(404, `Repository ${id} not found.`);
  const hits = (await mockSearchRepository(id, question.split(/\W+/).find((w) => w.length > 3) ?? "cache"))
    .results.slice(0, 3);
  const sources = hits.map((h, i) => ({
    id: `S${i + 1}`,
    node_id: h.id,
    file_node_id: h.file_node_id,
    kind: h.kind,
    name: h.name,
    path: h.path,
    start_line: h.start_line,
    end_line: h.end_line,
    url: `https://github.com/example/minicache/blob/main/${h.path}#L${h.start_line}-L${h.end_line}`,
    cited: i < 2,
  }));
  if (sources.length === 0) {
    return {
      question,
      answer: "Mock mode: no matching code, so there is nothing to cite.",
      answerable: false,
      sources: [],
      model: "mock",
    };
  }
  const cites = sources.filter((s) => s.cited).map((s) => `[${s.id}]`).join(" ");
  return {
    question,
    answer: `Mock mode answer. \`${sources[0].name}\` is where this starts ${cites}.

- Set NEXT_PUBLIC_USE_MOCKS=false for real answers.`,
    answerable: true,
    sources,
    model: "mock",
  };
}

// --- Fake Python package: "minicache" (src/ layout) ---

type SymbolSpec = [kind: GraphSymbol["kind"], name: string, start: number, end: number];

interface FileSpec {
  path: string;
  symbols: SymbolSpec[];
  imports: string[];
}

const MOCK_FILES: FileSpec[] = [
  {
    path: "src/minicache/__init__.py",
    symbols: [],
    imports: ["src/minicache/core.py", "src/minicache/backends/memory.py", "src/minicache/serializers.py"],
  },
  {
    path: "src/minicache/core.py",
    symbols: [
      ["class", "Cache", 12, 88],
      ["function", "get_default_cache", 91, 98],
    ],
    imports: [
      "src/minicache/backends/base.py",
      "src/minicache/serializers.py",
      "src/minicache/exceptions.py",
      "src/minicache/utils.py",
    ],
  },
  {
    path: "src/minicache/exceptions.py",
    symbols: [
      ["class", "CacheError", 1, 3],
      ["class", "KeyTooLongError", 6, 8],
      ["class", "SerializationError", 11, 13],
    ],
    imports: [],
  },
  {
    path: "src/minicache/utils.py",
    symbols: [
      ["function", "make_key", 5, 19],
      ["function", "now_seconds", 22, 24],
    ],
    imports: [],
  },
  {
    path: "src/minicache/serializers.py",
    symbols: [
      ["class", "JSONSerializer", 8, 27],
      ["class", "PickleSerializer", 30, 45],
      ["function", "get_serializer", 48, 55],
    ],
    imports: ["src/minicache/exceptions.py"],
  },
  {
    path: "src/minicache/decorators.py",
    symbols: [["function", "cached", 7, 40]],
    imports: ["src/minicache/core.py", "src/minicache/utils.py"],
  },
  {
    path: "src/minicache/backends/__init__.py",
    symbols: [],
    imports: [
      "src/minicache/backends/base.py",
      "src/minicache/backends/memory.py",
      "src/minicache/backends/redis.py",
    ],
  },
  {
    path: "src/minicache/backends/base.py",
    symbols: [["class", "BaseBackend", 6, 34]],
    imports: ["src/minicache/exceptions.py"],
  },
  {
    path: "src/minicache/backends/memory.py",
    symbols: [["class", "MemoryBackend", 9, 62]],
    imports: ["src/minicache/backends/base.py", "src/minicache/utils.py"],
  },
  {
    path: "src/minicache/backends/redis.py",
    symbols: [
      ["class", "RedisBackend", 11, 74],
      ["function", "from_url", 77, 85],
    ],
    imports: ["src/minicache/backends/base.py", "src/minicache/serializers.py"],
  },
  {
    path: "tests/test_core.py",
    symbols: [
      ["function", "test_set_and_get", 6, 12],
      ["function", "test_expiry", 15, 24],
      ["function", "test_missing_key_returns_default", 27, 31],
    ],
    imports: ["src/minicache/core.py", "src/minicache/backends/memory.py"],
  },
];

function buildMockGraph(): Graph {
  const idByPath = new Map<string, number>();
  let symbolId = 1000;

  const nodes: GraphNode[] = MOCK_FILES.map((file, i) => {
    const id = i + 1;
    idByPath.set(file.path, id);
    return {
      id,
      kind: "file",
      name: file.path.split("/").pop() ?? file.path,
      path: file.path,
      symbols: file.symbols.map(([kind, name, start_line, end_line]) => ({
        id: symbolId++,
        kind,
        name,
        start_line,
        end_line,
      })),
    };
  });

  let edgeId = 1;
  const edges: GraphEdge[] = MOCK_FILES.flatMap((file) =>
    file.imports.map((target) => ({
      id: edgeId++,
      source: idByPath.get(file.path)!,
      target: idByPath.get(target)!,
      kind: "imports" as const,
      confidence: "exact" as const,
    })),
  );

  return { nodes, edges };
}
