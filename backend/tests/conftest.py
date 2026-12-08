import os
import tempfile
from pathlib import Path

# Configure before any `app` import: SQLite instead of Postgres, Celery tasks run inline (no Redis).
_TMP = tempfile.mkdtemp(prefix="repograph-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP) / 'test.db'}"
os.environ["REDIS_URL"] = "memory://"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "true"
os.environ["GITHUB_TOKEN"] = "test-token"
# Never use a real LLM key from the developer's .env or shell; tests mock the provider.
os.environ["LLM_PROVIDER"] = "gemini"
os.environ["GEMINI_API_KEY"] = ""
os.environ["ANTHROPIC_API_KEY"] = ""

import tarfile  # noqa: E402
from collections.abc import Iterator  # noqa: E402

import fakeredis  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.api.repositories as api_module  # noqa: E402
import app.worker.tasks as tasks_module  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db.models import Base  # noqa: E402
from app.db.session import engine  # noqa: E402
from app.github.client import GitHubError  # noqa: E402
from app.llm.limits import AskLimiter  # noqa: E402
from app.main import app  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
SHA = "a" * 40


@pytest.fixture
def sample_repo() -> Path:
    return FIXTURES / "sample_repo"


@pytest.fixture
def fake_redis() -> fakeredis.FakeRedis:
    """In-memory Redis for Ask's usage limiter (fresh per test)."""
    return fakeredis.FakeRedis()


@pytest.fixture
def client(fake_redis: fakeredis.FakeRedis) -> Iterator[TestClient]:
    Base.metadata.drop_all(engine)
    app.dependency_overrides[api_module.get_ask_limiter] = lambda: AskLimiter(fake_redis, get_settings())
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.pop(api_module.get_ask_limiter, None)


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch, sample_repo: Path) -> dict[str, int]:
    calls = {"commit": 0, "tarball": 0}

    def fake_commit(ref):
        calls["commit"] += 1
        if ref.name == "missing":
            raise GitHubError(404, f"Repository {ref.owner}/{ref.name} was not found, or it is private.")
        return SHA

    def fake_tarball(ref, sha, dest: Path, max_bytes: int) -> None:
        calls["tarball"] += 1
        with tarfile.open(dest, "w:gz") as tar:
            tar.add(sample_repo, arcname=f"{ref.owner}-{ref.name}-{sha[:7]}")

    monkeypatch.setattr(api_module, "get_latest_commit", fake_commit)
    monkeypatch.setattr(tasks_module, "download_tarball", fake_tarball)
    return calls
