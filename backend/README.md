# RepoGraph backend

FastAPI API + Celery worker. Alpha: parses Python repos into a file-level import graph.

## Run locally

```bash
# repo root
cp .env.example .env              # add GITHUB_TOKEN
docker compose up -d db redis

# backend/
python -m venv .venv
source .venv/bin/activate         # Windows (Git Bash): source .venv/Scripts/activate
pip install -r requirements.txt

uvicorn app.main:app --reload     # API on :8000, creates tables on startup
celery -A app.worker.celery_app worker --loglevel=info --concurrency=2
# Windows: Celery's default prefork pool doesn't work there, so add --pool=threads
```

Then in `frontend/.env.local` set `NEXT_PUBLIC_USE_MOCKS=false` and restart `npm run dev`.

**No Docker?** For a quick single-process smoke run, use SQLite and run tasks inline. The POST blocks
until parsing finishes, so you won't see progress:

```bash
DATABASE_URL=sqlite:///./dev.db CELERY_TASK_ALWAYS_EAGER=true REDIS_URL=memory:// uvicorn app.main:app
```

## Test and lint

```bash
pytest                       # SQLite + eager Celery + mocked GitHub; no services needed
ruff check . && ruff format .
```

## Layout

- `app/api/`: route handlers (thin)
- `app/schemas/`: Pydantic API contract (keep in sync with `frontend/lib/api.ts`)
- `app/github/`: URL normalization, commit lookup, tarball download, safe extraction
- `app/parser/`: file filters, Tree-sitter extraction, import resolution
- `app/db/`: models, session, repository and graph queries
- `app/worker/`: Celery app, `parse_repository` task, indexer that writes files/nodes/edges
