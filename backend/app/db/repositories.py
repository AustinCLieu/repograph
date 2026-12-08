"""Repository rows: dedup-by-commit import, status updates, cleanup."""

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Edge, File, Node, Repository
from app.github.urls import RepoRef


def _find(db: Session, ref: RepoRef, sha: str) -> Repository | None:
    return db.scalars(
        select(Repository).where(
            Repository.owner == ref.owner, Repository.name == ref.name, Repository.commit_hash == sha
        )
    ).first()


def find_or_create_repository(db: Session, ref: RepoRef, sha: str) -> tuple[Repository, bool]:
    """Return (repository, should_enqueue).

    Only the request that creates the row (or that flips a `failed` row back to `pending` for a retry)
    gets should_enqueue=True; the unique (owner, name, commit_hash) constraint settles races.
    """
    existing = _find(db, ref, sha)
    if existing is not None:
        if existing.status != "failed":
            return existing, False
        result = db.execute(
            update(Repository)
            .where(Repository.id == existing.id, Repository.status == "failed")
            .values(status="pending", error=None, files_parsed=0, files_total=0)
        )
        db.commit()
        db.refresh(existing)
        return existing, result.rowcount == 1

    repo = Repository(github_url=ref.url, owner=ref.owner, name=ref.name, commit_hash=sha, status="pending")
    db.add(repo)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = _find(db, ref, sha)
        if existing is None:  # pragma: no cover - the conflicting row must exist
            raise
        return existing, False
    return repo, True


def clear_repository_graph(db: Session, repository_id: int) -> None:
    """Delete parsed output so a task can safely re-run for the same repository."""
    db.execute(delete(Edge).where(Edge.repository_id == repository_id))
    db.execute(update(Node).where(Node.repository_id == repository_id).values(parent_id=None))
    db.execute(delete(Node).where(Node.repository_id == repository_id))
    db.execute(delete(File).where(File.repository_id == repository_id))


def mark_failed(db: Session, repository_id: int, message: str) -> None:
    db.execute(
        update(Repository).where(Repository.id == repository_id).values(status="failed", error=message)
    )
    db.commit()


def claim_for_parsing(db: Session, repository_id: int) -> bool:
    """Atomically move a repository from `pending` to `parsing`. Returns False if another delivery of the
    task already claimed it (or it is ready/failed), so duplicate deliveries never run concurrently."""
    result = db.execute(
        update(Repository)
        .where(Repository.id == repository_id, Repository.status == "pending")
        .values(status="parsing", error=None, files_parsed=0, files_total=0)
    )
    db.commit()
    return result.rowcount == 1


def pending_repository_ids(db: Session) -> list[int]:
    """Rows waiting for a worker. Their queue message may have been lost (e.g. Redis restarted)."""
    return list(
        db.scalars(select(Repository.id).where(Repository.status == "pending").order_by(Repository.id))
    )


def fail_stuck_parsing(db: Session) -> int:
    """On worker startup, mark rows stuck in `parsing` (from a dead worker) failed so users can retry."""
    result = db.execute(
        update(Repository)
        .where(Repository.status == "parsing")
        .values(status="failed", error="Parsing was interrupted. Submit the repository again to retry.")
    )
    db.commit()
    return result.rowcount
