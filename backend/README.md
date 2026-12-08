# RepoGraph backend

FastAPI API + Celery worker. Parses public Python repositories into a file-level import graph and serves code
search and Ask Codebase (Gemini by default, with Redis-backed usage limits).
See the [root README](../README.md) for the full setup guide.

## Run locally

```bash
# repo root
cp .env.example .env              # add GITHUB_TOKEN, and GEMINI_API_KEY for Ask
docker compose up -d db redis

# backend/
python -m venv .venv
source .venv/bin/activate         # Windows (Git Bash): source .venv/Scripts/activate
pip install -r requirements.txt

uvicorn app.main:app --reload     # API on :8000, creates tables on startup
celery -A app.worker.celery_app worker --loglevel=info --concurrency=2
# Windows: Celery's default prefork pool doesn't work there, so add --pool=threads
```

Redis must be **6.2 or newer** (Celery's Redis transport uses `ZADD ... GT`); the `redis:7` image in
`docker-compose.yml` is fine, but the old native Windows Redis 5 port makes the worker crash on startup.

The worker re-enqueues `pending` repositories on startup (e.g. if Redis lost the queued job), so if an
import sits in "Queued…" forever, restart the worker.

The frontend uses the real backend unless `NEXT_PUBLIC_USE_MOCKS=true` in `frontend/.env.local`.

**No Docker?** For a quick single-process smoke run, use SQLite and run tasks inline. The POST blocks
until parsing finishes, so you won't see progress:

```bash
DATABASE_URL=sqlite:///./dev.db CELERY_TASK_ALWAYS_EAGER=true REDIS_URL=memory:// uvicorn app.main:app
```

Ask needs a real Redis for its usage limits, so in this mode it returns 503 (by design: it fails closed).
Everything else works.

## Test and lint

```bash
pytest                       # SQLite + eager Celery + mocked GitHub and LLM; no services or keys needed
ruff check . && ruff format .
```

## Layout

- `app/api/`: route handlers (thin)
- `app/schemas/`: Pydantic API contract (keep in sync with `frontend/lib/api.ts`)
- `app/github/`: URL normalization, commit lookup, tarball download, safe extraction
- `app/parser/`: file filters, Tree-sitter extraction, import resolution
- `app/db/`: models, session, repository, graph, and search queries
- `app/worker/`: Celery app, `parse_repository` task, indexer that writes files/nodes/edges
- `app/llm/limits.py`: Ask usage limits (per-client rate limits, server-wide daily cap, concurrency cap) in Redis
- `app/llm/`: Ask: `retrieval.py` (keyword retrieval + excerpt packing), `prompt.py` (system prompt, escaping),
  `client.py` (provider selection and key check), `providers/gemini_provider.py` (default, `google-genai` SDK) and
  `providers/anthropic_provider.py` (optional), `errors.py`, `ask.py` (orchestration, citation validation)

Ask needs `GEMINI_API_KEY` (free at https://aistudio.google.com/apikey); without it
`POST /api/repositories/{id}/ask` returns 503 and everything else works. Optional: `GEMINI_MODEL`,
`LLM_MAX_OUTPUT_TOKENS`, `LLM_TIMEOUT_SECONDS`, or `LLM_PROVIDER=anthropic` with `ANTHROPIC_API_KEY`
(see `.env.example`).
