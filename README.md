# RepoGraph

RepoGraph turns a public GitHub repository into an interactive graph of its files, classes, functions, and import dependencies, and answers questions about the code with citations to the exact lines, so you can understand code you didn't write faster than by clicking through files.

Built for CS 146S (Stanford) by Austin Lieu and Alan Huang.

![RepoGraph showing pallets/itsdangerous: search results in the sidebar, the import graph centered on signer.py, and its classes and functions in the details panel](docs/screenshot.png)

## Status

**Alpha.** Everything runs locally. Paste a public **Python** repository URL, a background worker parses it, and the browser shows a file-level import graph you can explore, search, and ask questions about.

### What works today

- **Import a repo by URL.** Accepts `https://github.com/owner/name` (with or without scheme, `www.`, trailing `/`, or `.git`). Invalid, private, nonexistent, empty, and too-large repos return a clear error message.
- **Background parsing with live progress.** A Celery worker downloads the repository tarball at its latest commit, extracts it safely, and parses every `.py` file with Tree-sitter. The UI polls and shows `Parsing N / M files`.
- **Caching by commit.** Importing the same repo at the same commit returns the existing result instantly instead of parsing again. A failed import can be retried by submitting it again.
- **File-level import graph.** Every Python file is a node; `import` / `from ... import` statements that resolve to a file in the repo become edges (relative imports, `src/` layouts, and packages are handled). External packages are dropped, and ambiguous imports are dropped rather than guessed. Laid out left-to-right with dagre; pan, zoom, drag, and minimap.
- **File details.** Click a file to see its classes, functions, and methods with line ranges, plus the files it imports and the files that import it. Edges of the selected file are highlighted, and if the details panel would cover the selected file, the graph pans just enough to keep it visible.
- **Focus mode.** With a file selected, **Focus on selection** shows only that file, the files it imports, and the files that import it, laid out importers → file → imports. Click a neighbor to move the focus to it. **Show all files** returns to the full graph at the exact pan and zoom you left.
- **Search.** Find files, classes, functions, and methods by name, by path (`itsdangerous/timed`), or by `Class.method` (`Signer.unsign`). Results are ranked (exact name, then prefix, then substring, then path match). Clicking a result selects its file in the graph, pans to it, and highlights the symbol in the details panel.
- **Ask.** Ask a question in plain English ("How does `TimestampSigner` check expiry?"). The answer cites numbered sources. Each source is a real file and line range from the analyzed commit, with a link to GitHub and a button to show it in the graph. If the retrieved code doesn't answer the question, it says so instead of guessing. See [How Ask works](#how-ask-works).
- **Robust jobs.** Parse tasks are safe to re-run, duplicate deliveries are no-ops, rows left `parsing` by a dead worker are marked failed, and `pending` rows whose queue message was lost are re-enqueued when a worker starts.

### Not built yet

These are designed (see [CLAUDE.md](CLAUDE.md)) but **not implemented**:

- JavaScript / TypeScript parsing (Python only today).
- Function-to-function `calls` edges.
- Folder grouping, drill-down, and aggregated edges (the graph shows all files at once; focus mode narrows it to one file's neighborhood).
- Postgres full-text search (`tsvector` / `pg_trgm`). Search is substring matching, and Ask uses keyword retrieval over stored source.
- `GET /api/repositories/{id}/nodes/{nodeId}`, rate limiting (including for Ask), Alembic migrations, and deployment.

## Architecture

```
 Next.js frontend ──REST/JSON──▶ FastAPI backend ──▶ GitHub API (commit sha, tarball)
  (React Flow + dagre)              │   │   │
                                    │   │   └──▶ Anthropic API (Ask only: answers from retrieved excerpts)
                                    │   └──▶ PostgreSQL  (repo status, files + source, nodes, edges)
                                    ▼                ▲
                                  Redis ──jobs──▶ Celery worker
                               (queue only)     download → safe extract → Tree-sitter parse → write graph
```

- The frontend talks **only** to the backend REST API (`frontend/lib/api.ts`). The LLM API key stays on the server.
- Redis holds only queued jobs. All durable state (status, progress, files, graph) lives in Postgres, and the UI reads status from there through the API.
- Code from analyzed repositories is **never executed**, only read and parsed. Tarball extraction rejects absolute paths, `..` traversal, and archives over the size cap, and skips symlinks and special files.

### Import flow

1. `POST /api/repositories` normalizes the URL and asks GitHub for the default branch's latest commit.
2. If `(owner, name, commit)` already exists, it returns that id. Otherwise it inserts a `pending` row and enqueues `parse_repository`. A unique constraint means simultaneous requests enqueue only once.
3. The worker claims the row (`pending → parsing`), downloads the tarball, parses files, writes `files`, `nodes` (file / class / function), and `edges` (`contains`, `defines`, `imports`), updating progress as it goes, then sets `ready` (or `failed` with an error message).
4. The frontend polls `GET /api/repositories/{id}` every 1.5 s, then loads the graph.

### API

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/repositories` | `{ "github_url": "..." }` → `{ id, status }` |
| `GET` | `/api/repositories/{id}` | Status (`pending` / `parsing` / `ready` / `failed`), progress, error |
| `GET` | `/api/repositories/{id}/graph` | All file nodes (with their classes/functions) and resolved `imports` edges |
| `GET` | `/api/repositories/{id}/search?q=&limit=` | Ranked matching files, classes, and functions (`limit` 1–100, default 50) |
| `POST` | `/api/repositories/{id}/ask` | `{ "question": "..." }` (3–1000 chars) → `{ answer, answerable, sources[], model }` |
| `GET` | `/api/health` | Liveness check |

Interactive docs are at http://localhost:8000/docs when the API is running. The Pydantic models in `backend/app/schemas/` are the contract, mirrored by the TypeScript types in `frontend/lib/api.ts`.

### How Ask works

Ask is retrieval followed by a single LLM call. It uses no vector database or embeddings: questions about code usually name identifiers, and keyword matching on stored source finds them reliably on repos of this size.

1. **Retrieve** (`backend/app/llm/retrieval.py`). The question is split into identifier-like terms. `Signer.unsign`, `snake_case` and `camelCase` parts, and anything in `` `backticks` `` all count, and common English words are dropped. Classes, functions, and files are scored by name, qualified name, path, docstring, and source text. Library code ranks above tests unless the question is about tests.
2. **Pack.** The best matches become numbered excerpts (`S1`, `S2`, …) sliced from the stored file contents, with real line numbers. Limits: 12 excerpts, 150 lines each, about 48k characters in total. Long classes contribute only their header. The model also gets the repo's list of Python file paths for orientation, which it can't cite. Broad questions with no matching terms ("What does this repo do?") fall back to the package entry points.
3. **Answer** (`backend/app/llm/prompt.py`, `client.py`). Claude gets the excerpts and the question and must answer only from the excerpts, cite them as `[S1]`, and set `answerable: false` when they're not enough. The output is structured JSON (`answer`, `cited_sources`, `answerable`).
4. **Validate** (`backend/app/llm/ask.py`). Any citation to an excerpt the server didn't send is removed from the answer. Source paths, line ranges, and GitHub links are built from the server's own excerpt records, never from model output. Links point at the analyzed commit (`/blob/{sha}/path#L10-L42`).

**Security.** Repository code and the question are untrusted input. They're wrapped in tags, and any tag-like text inside them is escaped, so a file can't close its own excerpt and inject instructions. The system prompt tells the model to treat their contents as data. Repository code is never executed. The answer is rendered as plain text with inline code and citation buttons, never as HTML, and only `https://github.com` links are shown.

**Limits and failures.** Questions are capped at 1,000 characters and answers at about 6,000. Output is capped at `LLM_MAX_OUTPUT_TOKENS`, and each call times out after `LLM_TIMEOUT_SECONDS` with one retry. Each failure returns a clear status with a message, which the UI shows with a **Try again** button:

| Situation | Response |
|---|---|
| No API key configured | `503` "Ask is not configured on this server" |
| Provider rate limit | `503` |
| Timeout | `504` |
| Rejected key, provider outage, refusal, truncated or malformed output | `502` |
| Repository not ready | `409` |
| Unknown repository | `404` |

**Scope.** Only Python files are stored, so Ask can't see READMEs, docs, or configuration files and will say so. It has no memory of previous questions. Answers are generated text and can be wrong. Use the citations to check them.

**Provider.** Anthropic Claude through the official `anthropic` Python SDK. The default model is `claude-opus-5-5` at `medium` effort. On models that support it, requests opt into Anthropic's server-side refusal fallback (a beta), which retries a declined request on a fallback model. Set `LLM_REFUSAL_FALLBACK=false` to turn it off.

## Local setup

### Prerequisites

- Python 3.12+
- Node.js 20+
- PostgreSQL 16 and Redis **6.2 or newer** (Celery's Redis transport uses `ZADD ... GT`). The easiest way to get both is Docker (`docker compose`). Without Docker, any local Postgres plus Redis ≥ 6.2 on the default ports works. Note that the old native Windows Redis 5 port is too old.
- A GitHub personal access token (optional but recommended; no scopes needed). Without one, GitHub allows 60 API requests/hour, and each import uses 2.
- An Anthropic API key for Ask (optional). Everything else works without one, and Ask shows a "not configured" message.

### 1. Start Postgres and Redis

```bash
docker compose up -d db redis
```

This starts Postgres on `localhost:5432` (user, password, and database all `repograph`) and Redis on `localhost:6379`.

### 2. Configure environment

```bash
cp .env.example .env                       # then set GITHUB_TOKEN (and LLM_API_KEY for Ask)
cp frontend/.env.example frontend/.env.local
```

### 3. Backend API and worker

```bash
cd backend
python -m venv .venv
source .venv/bin/activate                  # Windows (Git Bash): source .venv/Scripts/activate
pip install -r requirements.txt

uvicorn app.main:app --reload              # API on http://localhost:8000 (creates tables on startup)
```

In a second terminal (same venv):

```bash
cd backend
celery -A app.worker.celery_app worker --loglevel=info --concurrency=2
# Windows: add --pool=threads (Celery's default prefork pool doesn't work on Windows)
```

### 4. Frontend

```bash
cd frontend
npm install
npm run dev                                # http://localhost:3000
```

Open http://localhost:3000. The URL box is prefilled with `https://github.com/pallets/itsdangerous`; click **Analyze**.

To work on the UI without the backend, set `NEXT_PUBLIC_USE_MOCKS=true` in `frontend/.env.local` (a repo name containing `fail` simulates a parse failure).

### Environment variables

| Variable | Where | Default | Purpose |
|---|---|---|---|
| `DATABASE_URL` | `.env` | `postgresql+psycopg://repograph:repograph@localhost:5432/repograph` | Postgres connection (plain `postgres://` URLs are accepted) |
| `REDIS_URL` | `.env` | `redis://localhost:6379/0` | Celery broker |
| `GITHUB_TOKEN` | `.env` | *(empty)* | GitHub token: 5,000 requests/hour instead of 60 |
| `CORS_ORIGINS` | `.env` | `http://localhost:3000` | Comma-separated origins allowed to call the API |
| `LLM_API_KEY` | `.env` | *(empty)* | Anthropic API key for Ask (`ANTHROPIC_API_KEY` also works). Without it, Ask returns 503 and the rest of the app works |
| `LLM_MODEL` | `.env` | `claude-opus-5-5` | Claude model used for Ask |
| `LLM_EFFORT` | `.env` | `medium` | `low` / `medium` / `high` / `xhigh` / `max`: higher is more thorough but slower and costlier |
| `LLM_MAX_OUTPUT_TOKENS` | `.env` | `8000` | Output cap per answer |
| `LLM_TIMEOUT_SECONDS` | `.env` | `45` | Per-request timeout (one retry) |
| `LLM_REFUSAL_FALLBACK` | `.env` | `true` | Use Anthropic's server-side refusal fallback (beta) on supported models |
| `NEXT_PUBLIC_API_URL` | `frontend/.env.local` | `http://localhost:8000` | Backend URL used by the browser |
| `NEXT_PUBLIC_USE_MOCKS` | `frontend/.env.local` | `false` | `true` serves fake data from `lib/mocks.ts` |

The backend reads `.env` from the repo root or `backend/`. Never commit `.env` files. The API key is never logged or sent to the browser.

## Tests and linting

```bash
# backend/  (SQLite + inline Celery + mocked GitHub and LLM; no services or API keys needed)
pytest
ruff check . && ruff format --check .

# frontend/
npm test          # Vitest + React Testing Library
npm run lint
npm run build
```

CI (`.github/workflows/ci.yml`) runs all of the above on pull requests and on pushes to `main`.

## Limits and known limitations

- **Python only.** Other languages are ignored, and a repository with no `.py` files is rejected.
- **Default branch only.** It always imports the latest commit of the default branch; no branch or tag selection.
- **Size limits.** At most 2,000 parsable files; files over 500 KB, minified files, and `node_modules/`, `dist/`, `build/`, `vendor/`, `.venv/`, and `__pycache__/` are skipped. Tarballs are capped at 200 MB (1 GB extracted).
- **Static analysis only.** Imports are resolved from syntax, so dynamic imports (`importlib`, `__import__`) and `sys.path` manipulation aren't seen. Imports that match files under two different source roots are dropped instead of guessed.
- **Symbols.** Top-level classes and functions plus methods directly inside top-level classes. Nested functions and classes aren't listed.
- **Large graphs.** All files render at once, which gets crowded for repos with hundreds of files (folder grouping is planned).
- **Search** is case-insensitive substring matching on names and paths, not on docstrings or code.
- **Ask** only sees Python source and at most 12 excerpts per question, so questions spanning many files may get a partial answer, which it flags. There's no per-client rate limit yet, so anyone who can reach the API can spend the configured key.
- **Re-parse for overload fixes.** Repositories parsed before the `@overload` fix (functions with `@typing.overload` stubs) keep the stub's line range until they're imported at a new commit or their rows are cleared.
- **Local only.** No deployment config or authentication yet.

## Project layout

```
backend/
  app/
    api/          route handlers (thin)
    schemas/      Pydantic request/response models (the API contract)
    github/       URL normalization, commit lookup, tarball download, safe extraction
    parser/       file filters, Tree-sitter extraction, import resolution
    db/           SQLAlchemy models, session, repository / graph / search queries
    worker/       Celery app, parse_repository task, indexer
    llm/          Ask: retrieval, prompt building, Anthropic client, answer validation
  tests/          pytest suite + fixtures/sample_repo
frontend/
  app/            Next.js App Router page
  components/     ImportForm, GraphView, DetailsPanel, Sidebar, SearchPanel, AskPanel
  lib/            api.ts (typed client), answer.ts (answer parsing), graph.ts (focus/viewport helpers), mocks.ts
docker-compose.yml  local Postgres + Redis
CLAUDE.md         full system design and conventions
```
