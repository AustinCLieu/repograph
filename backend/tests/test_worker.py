"""Worker robustness: atomic claim (duplicate deliveries are no-ops) and startup recovery."""

import tarfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

import app.worker.tasks as tasks_module
from app.db.models import Base, Node, Repository
from app.db.session import SessionLocal, engine
from app.worker.celery_app import recover_on_startup
from app.worker.tasks import parse_repository


@pytest.fixture
def db() -> Iterator[Session]:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        yield session


@pytest.fixture
def downloads(monkeypatch: pytest.MonkeyPatch, sample_repo: Path) -> list[int]:
    calls: list[int] = []

    def fake_tarball(ref, sha, dest: Path, max_bytes: int) -> None:
        calls.append(1)
        with tarfile.open(dest, "w:gz") as tar:
            tar.add(sample_repo, arcname=f"{ref.owner}-{ref.name}-{sha[:7]}")

    monkeypatch.setattr(tasks_module, "download_tarball", fake_tarball)
    return calls


def _repo(db: Session, name: str, status: str) -> int:
    repo = Repository(
        github_url=f"https://github.com/acme/{name}",
        owner="acme",
        name=name,
        commit_hash="b" * 40,
        status=status,
    )
    db.add(repo)
    db.commit()
    return repo.id


def _status(db: Session, repo_id: int) -> str:
    db.expire_all()
    return db.get(Repository, repo_id).status


def test_task_parses_a_pending_repository(db: Session, downloads: list[int]) -> None:
    repo_id = _repo(db, "a", "pending")
    parse_repository(repo_id)
    assert _status(db, repo_id) == "ready"
    assert len(downloads) == 1


@pytest.mark.parametrize("status", ["parsing", "ready", "failed"])
def test_task_skips_rows_that_are_not_pending(db: Session, downloads: list[int], status: str) -> None:
    # e.g. a duplicate delivery while another worker thread is mid-parse must not clear its rows.
    repo_id = _repo(db, "a", status)
    parse_repository(repo_id)
    assert _status(db, repo_id) == status
    assert downloads == []


def test_duplicate_delivery_does_not_reparse(db: Session, downloads: list[int]) -> None:
    repo_id = _repo(db, "a", "pending")
    parse_repository(repo_id)
    nodes_after_first = db.query(Node).filter_by(repository_id=repo_id).count()
    parse_repository(repo_id)
    assert len(downloads) == 1
    assert db.query(Node).filter_by(repository_id=repo_id).count() == nodes_after_first > 0


def test_task_ignores_missing_repository(db: Session, downloads: list[int]) -> None:
    parse_repository(12345)
    assert downloads == []


def test_startup_recovery_fails_stuck_and_requeues_pending(db: Session, downloads: list[int]) -> None:
    pending = _repo(db, "pending", "pending")  # its queue message was lost
    stuck = _repo(db, "stuck", "parsing")  # a worker died mid-parse
    ready = _repo(db, "ready", "ready")

    recover_on_startup()  # Celery runs eagerly in tests, so the re-enqueued task runs inline

    assert _status(db, pending) == "ready"
    assert _status(db, stuck) == "failed"
    assert "interrupted" in db.get(Repository, stuck).error
    assert _status(db, ready) == "ready"
    assert len(downloads) == 1
