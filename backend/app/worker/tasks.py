import logging
import tempfile
from pathlib import Path

from celery.exceptions import SoftTimeLimitExceeded

from app.config import get_settings
from app.db.models import Repository
from app.db.repositories import claim_for_parsing, clear_repository_graph
from app.db.session import SessionLocal
from app.github.archive import UnsafeArchiveError, safe_extract
from app.github.client import GitHubError, download_tarball
from app.github.urls import RepoRef
from app.worker.celery_app import celery_app
from app.worker.indexer import RepositoryRejected, index_source_tree

logger = logging.getLogger(__name__)


@celery_app.task(name="parse_repository")
def parse_repository(repo_id: int) -> None:
    """Download, extract, and parse one repository. Safe to re-run: clears partial output first."""
    settings = get_settings()
    with SessionLocal() as db:
        if not claim_for_parsing(db, repo_id):
            # Missing, already parsing (duplicate delivery), ready, or failed: nothing to do.
            logger.info("parse_repository: repository %s is not pending; skipping", repo_id)
            return
        repo = db.get(Repository, repo_id)
        if repo is None:  # pragma: no cover - the claim just matched this row
            return

        try:
            clear_repository_graph(db, repo_id)
            db.commit()

            with tempfile.TemporaryDirectory(prefix="repograph-") as tmp:
                tar_path = Path(tmp) / "repo.tar.gz"
                download_tarball(
                    RepoRef(owner=repo.owner, name=repo.name),
                    repo.commit_hash,
                    tar_path,
                    settings.max_tarball_bytes,
                )
                src = Path(tmp) / "src"
                src.mkdir()
                safe_extract(tar_path, src, settings.max_extracted_bytes)
                tar_path.unlink()
                index_source_tree(db, repo, src, settings)

            repo.status = "ready"
            db.commit()
            logger.info(
                "Parsed repository %s (%s/%s): %d files", repo_id, repo.owner, repo.name, repo.files_total
            )
        except SoftTimeLimitExceeded:
            _fail(db, repo_id, "Parsing took too long and was stopped.")
        except GitHubError as exc:
            _fail(db, repo_id, exc.message)
        except (RepositoryRejected, UnsafeArchiveError) as exc:
            _fail(db, repo_id, str(exc))
        except Exception:
            logger.exception("parse_repository failed for repository %s", repo_id)
            _fail(db, repo_id, "Unexpected error while parsing the repository.")


def _fail(db, repo_id: int, message: str) -> None:
    db.rollback()
    clear_repository_graph(db, repo_id)
    repo = db.get(Repository, repo_id)
    if repo is not None:
        repo.status = "failed"
        repo.error = message
    db.commit()
