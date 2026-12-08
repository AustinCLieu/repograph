# RepoGraph

RepoGraph is a web app that turns a public GitHub repository into an interactive graph of its files, classes, functions, and dependencies, and answers natural-language questions about the codebase with links back to source. Built for CS 146S (Stanford) by Austin Lieu and Alan Huang.

**Users:** developers trying to understand code they didn't write (onboarding engineers, students, OSS contributors).
**Success means:** a user understands an unfamiliar repo faster than by browsing files manually.

## Current phase: Final release (everything runs locally)

The final release for CS 146S is merged into `main`. Sections further down (Graph display, /ask pipeline, Deployment) describe the full design; where the shipped code differs, it says so here or in a note in that section.

Shipped:
- Backend endpoints: `POST /api/repositories`, `GET /api/repositories/{id}`, `GET /api/repositories/{id}/graph` (returns **all file nodes + resolved `imports` edges**; no `parent` / `focus` params), `GET /api/repositories/{id}/search`, `POST /api/repositories/{id}/ask`.
- Celery task `parse_repository`: tarball download → safe extract → Tree-sitter parse of `.py` files → write `files`, `nodes` (file/class/function), `edges` (`contains`, `defines`, `imports`).
- Tables created with `Base.metadata.create_all()` on startup (no Alembic).
- Frontend: URL import form, progress polling, React Flow graph with **dagre** layout (pan/zoom, file details panel), Search panel, Ask panel with citation navigation, and focus mode.
- Search: `GET /api/repositories/{id}/search` (case-insensitive substring match over names/paths, ranked; no tsvector).
- Ask: `POST /api/repositories/{id}/ask` (code in `backend/app/llm/`, UI in `AskPanel`). It differs from the `/ask pipeline` section below: retrieval is keyword scoring over node metadata plus `LIKE` over `files.content` (no tsvector/pg_trgm, no neighbor expansion yet), the provider is Google Gemini by default (`google-genai` SDK, free-tier `gemini-3.5-flash-lite`, JSON output) with Anthropic as an optional alternative (`LLM_PROVIDER=anthropic`; one module per provider in `backend/app/llm/providers/`), and Ask has Redis-backed usage limits (`backend/app/llm/limits.py`: per-client minute/day windows, server-wide daily cap, concurrency semaphore; fails closed if Redis is down; `ASK_*` settings). Citations are validated against the excerpts sent; references are built server-side.
- Focus mode: client-side in `GraphView` (selected file + 1-hop imports/importers, compact layout, restores the previous viewport) over the existing full-graph response; no `focus` API param.
- Tests: pytest (SQLite, eager Celery, fakeredis, mocked GitHub and LLM) and Vitest + React Testing Library; CI runs both on pull requests and pushes to `main`.

Not built (designed below, but **don't build without agreeing with the team first**): JS/TS parsing, `calls` edges, drill-down/focus API params, `group_edges`, `/nodes/{id}`, rate limiting for endpoints other than Ask, authentication, Alembic, elkjs, deployment.

Demo/test repo: `https://github.com/pallets/itsdangerous` (small, pure Python, `src/` layout).

### History: alpha milestone

The alpha goal was one end-to-end path on a laptop: paste a public **Python** repo URL → Celery worker parses it → a file-level import graph renders in the browser. Alpha scope was the first three endpoints above, the `parse_repository` task, `create_all()` tables, the import form, progress polling, the dagre graph with a file details panel, **placeholder panels** for Search and Ask, and basic tests (URL normalization, Python parser + import resolution on a fixture repo). Search, Ask, Ask usage limits, and focus mode were added after alpha.

## Architecture

```
Next.js frontend (Vercel) --REST/JSON--> FastAPI backend
                                           |-- GitHub API   (commit hash + tarball)
                                           |-- Redis        (Celery job queue, /ask rate limiting)
                                           |-- PostgreSQL   (status, files, graph; cached by commit hash)
                                           '-- LLM API      (answers /ask from retrieved context only)

Celery worker (separate process) <-- jobs from Redis
   downloads tarball -> Tree-sitter parse -> writes graph to Postgres
```

Rules:
- The **frontend only talks to the backend REST API**. Never to GitHub, Redis, Postgres, or the LLM.
- **Redis holds only temporary jobs.** All durable state (repo status, files, nodes, edges) lives in Postgres. The frontend reads status from Postgres via the API.
- **Never execute code from analyzed repos.** We only read and parse it.

## Import flow

1. `POST /api/repositories` normalizes the URL (lowercase owner/name, strip `.git` and trailing `/`), then gets the latest commit hash via `GET /repos/{owner}/{repo}/commits/HEAD`.
2. If `(owner, name, commit_hash)` exists in Postgres, return its id (already `ready` or in progress). Do not enqueue again.
3. Otherwise insert a row with status `pending`, enqueue Celery task `parse_repository(repo_id)`, and return the id immediately. The unique constraint on `(owner, name, commit_hash)` prevents duplicate parses from simultaneous requests: only the request that created the row enqueues.
4. The worker sets status `parsing`, downloads `GET /repos/{owner}/{repo}/tarball/{sha}` (one request) into a temp dir, parses, writes files/nodes/edges, updates `files_parsed / files_total` as it goes, sets `ready` (or `failed` + `error`), and deletes the temp dir.
5. The frontend polls `GET /api/repositories/{id}` every 1–2 s and shows progress until `ready`.

Fetch limits and filters:
- Parse only `.py`, `.js`, `.jsx`, `.ts`, `.tsx`. Skip `node_modules/`, `dist/`, `build/`, `vendor/`, `.venv/`, `__pycache__/`, minified files, and files > 500 KB.
- Reject repos with more than **2,000** parsable files with a clear error message.
- When extracting the tarball, reject entries with absolute paths or `..` (path traversal) and cap total extracted size.
- Always send `GITHUB_TOKEN` (5,000 req/hr vs 60 unauthenticated).

## Parser and edge rules

Tree-sitter parses syntax only; it does not know types. **Never create an edge without evidence.**

| Edge kind | Meaning | How it's created | confidence |
|---|---|---|---|
| `contains` | folder → file, file → class, class → method | syntax tree | `exact` |
| `defines` | file → top-level function | syntax tree | `exact` |
| `imports` | file → file | resolve import paths to files in the repo (`from .auth import x`, `import x from './utils'`). External packages are dropped. | `exact` |
| `calls` | function → function | resolution chain below | `resolved` |

Call resolution: check in order, stop at the first match:
1. Function defined in the same file.
2. Name explicitly imported into the file → follow the import to its definition.
3. `self.x()` / `this.x()` inside a class → method `x` in the same class.
4. Anything else (e.g. `user.save()` with unknown type) → **do not create an edge**. Store the call name in the caller node's `unresolved_calls` list.

**Never** link calls by matching a name across the whole repo.

## Graph display

> As shipped: a flat file-level graph (dagre) with a client-side focus mode. Folder grouping, `group_edges`, backend slicing, and elkjs are design only.

- Default view is top-level folders. Clicking expands a folder → files → classes/functions.
- When groups are collapsed, edges between them are aggregated with a count (e.g. `auth → db (14 imports)`). Aggregates are precomputed by the worker into `group_edges`.
- Focus mode: one node plus its neighbors to a given depth, used for search results and `/ask` citations.
- The backend returns only the visible slice, never the full graph.
- Frontend layout uses **elkjs in a web worker** (supports nested nodes). Draw `resolved` edges dashed and `exact` edges solid.

## /ask pipeline

> As shipped: see "Current phase" above (keyword retrieval without tsvector/pg_trgm or neighbor expansion; excerpt ids `S1…` instead of node ids; Redis rate limiting is implemented).

1. Search: Postgres full-text search (`tsvector`) + `pg_trgm` over node names, qualified names, paths, docstrings, and code.
2. Expand: take the top hits and add 1-hop neighbors (callers, callees, imports).
3. Pack: slice source snippets from `files.content` by line range into a ~8–12k token budget, each labeled with its node id.
4. Ask the LLM, instructing it to cite node ids.
5. Validate: drop any cited id that isn't in the provided context; convert the rest to `path:start_line-end_line` references.

Rate-limit `/ask` per client using Redis. Embeddings (pgvector) are a stretch goal only if search recall is poor.

## API (contract — keep `frontend/lib/api.ts` and `backend/app/schemas/` in sync)

| Method | Endpoint | Input → Output |
|---|---|---|
| POST | `/api/repositories` | GitHub URL → repository id + status |
| GET | `/api/repositories/{id}` | → status, progress, error |
| GET | `/api/repositories/{id}/graph?parent={nodeId}` | → children of a node (omit `parent` for top level) + aggregated edges |
| GET | `/api/repositories/{id}/graph?focus={nodeId}&depth=1` | → node + neighborhood |
| GET | `/api/repositories/{id}/search?q=` | → matching files/classes/functions |
| POST | `/api/repositories/{id}/ask` | question → explanation + source references |
| GET | `/api/repositories/{id}/nodes/{nodeId}` | → node metadata, related nodes, unresolved calls |

Node ids in URLs are **integers**, never paths. If a request/response shape changes, update the Pydantic schema, the TypeScript types, and tests in the same change.

## Data model

- `repositories`: id, github_url, owner, name, commit_hash, status (`pending`/`parsing`/`ready`/`failed`), files_parsed, files_total, error, created_at. **Unique `(owner, name, commit_hash)`.**
- `files`: id, repository_id, path, language, size_bytes, content.
- `nodes`: id (int), repository_id, file_id, parent_id, kind (`folder`/`file`/`class`/`function`), name, qualified_name (e.g. `src/auth/login.py::LoginService.login`, unique per repository), start_line, end_line, docstring, unresolved_calls (JSON), search_vector (tsvector).
- `edges`: id, repository_id, source_node_id, target_node_id, kind (`contains`/`defines`/`imports`/`calls`), confidence (`exact`/`resolved`).
- `group_edges`: repository_id, source_node_id, target_node_id, kind, count.

## Repository layout

```
frontend/                Next.js + TypeScript + React Flow + elkjs
  app/                   routes/pages
  components/            graph view, search, Q&A panel, import progress
  lib/api.ts             typed client for the backend
backend/
  app/
    main.py              FastAPI entrypoint
    api/                 route handlers (thin: validate, call services, return)
    schemas/             Pydantic request/response models (the API contract)
    github/              commit lookup + tarball download/extract
    parser/              Tree-sitter parsing, import + call resolution
    db/                  SQLAlchemy models, session, Alembic migrations
    llm/                 retrieval, prompt building, LLM client
    worker/
      celery_app.py      Celery app + config
      tasks.py           parse_repository task
  tests/
    fixtures/            small sample repos for parser tests
docker-compose.yml       local Postgres + Redis
.github/workflows/       CI: lint + tests
.env.example
```

## Background jobs (Celery)

- Broker: Redis. No result backend (`task_ignore_result=True`); status lives in Postgres.
- Config: `task_acks_late=True`, `worker_prefetch_multiplier=1`, `task_time_limit=600`, concurrency 2.
- Celery tasks are **synchronous**. Use the sync SQLAlchemy session in the worker. To keep one DB layer, the API also uses the sync session (FastAPI endpoints can be plain `def`).
- On worker startup, mark any rows stuck in `parsing` as `failed` so users can retry.
- Tasks must be safe to re-run for the same `repo_id` (clear partial nodes/edges before writing).

## Commands

> Requires Python 3.12+ and Node 20+.

```bash
docker compose up -d db redis                     # local Postgres + Redis

# backend/
pip install -r requirements.txt
uvicorn app.main:app --reload                     # API on :8000 (creates tables on startup; no Alembic)
celery -A app.worker.celery_app worker --loglevel=info --concurrency=2
celery -A app.worker.celery_app flower            # optional job dashboard on :5555
pytest
ruff check . && ruff format .

# frontend/
npm install
npm run dev                                       # :3000
npm test                                          # Vitest + React Testing Library
npm run lint
```

## Environment variables

Copy `.env.example` to `.env`. Never commit `.env` or log secrets.

- `DATABASE_URL`: Postgres connection string
- `REDIS_URL`: Redis connection string (Celery broker + rate limiting)
- `GITHUB_TOKEN`: personal access token
- `GEMINI_API_KEY`: Gemini key for Ask (default provider). Optional: `GEMINI_MODEL`, `LLM_PROVIDER` (`gemini`/`anthropic`), `LLM_MAX_OUTPUT_TOKENS`, `LLM_TIMEOUT_SECONDS`; for Anthropic: `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `ANTHROPIC_EFFORT`, `ANTHROPIC_REFUSAL_FALLBACK`
- `NEXT_PUBLIC_API_URL`: backend URL for the frontend

## Deployment

Not deployed. The final release runs locally (Postgres + Redis in Docker Compose). Do not add deployment config without agreeing with the team. Possible future hosting: Vercel (frontend), AWS EC2 (API + worker + Redis in Docker), AWS RDS (Postgres).

## Conventions

- Type hints everywhere. Route handlers stay thin and call into `github/`, `parser/`, `db/`, `llm/`.
- TypeScript strict mode. All backend calls go through `lib/api.ts`.
- Invalid, private, nonexistent, or too-large repos return a clear 4xx with a message. A parse failure on one file is logged and skipped, not fatal.
- Any change to `parser/` or `llm/` retrieval needs tests. Use fixture repos in `backend/tests/fixtures/`. Mock GitHub and LLM calls in tests.

## Working in this repo (for AI agents)

- Read this file and the relevant module before editing. Prefer small, focused changes.
- Run the relevant tests and `ruff` before saying a task is done.
- Don't add dependencies or change the DB schema without saying so in your summary. Schema changes need an Alembic migration.
- Don't change the API contract silently (see API section).
- If a requirement is ambiguous, ask rather than guess.

## Open decisions

- LLM provider: decided: Gemini free tier by default; Anthropic kept as an optional paid alternative.
- Models: SQLAlchemy 2 (as shipped); SQLModel was considered and not adopted.