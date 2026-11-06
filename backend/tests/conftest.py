import os
import tempfile
from pathlib import Path

# Configure before any `app` import: SQLite instead of Postgres, Celery tasks run inline (no Redis).
_TMP = tempfile.mkdtemp(prefix="repograph-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP) / 'test.db'}"
os.environ["REDIS_URL"] = "memory://"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "true"
os.environ["GITHUB_TOKEN"] = "test-token"

import pytest  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_repo() -> Path:
    return FIXTURES / "sample_repo"
