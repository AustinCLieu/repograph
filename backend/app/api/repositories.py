import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.graph import load_graph
from app.db.models import Repository
from app.db.repositories import find_or_create_repository, mark_failed
from app.db.search import MAX_QUERY_LENGTH, search_nodes
from app.db.session import get_db
from app.github.client import GitHubError, get_latest_commit
from app.github.urls import InvalidRepositoryUrl, normalize_github_url
from app.llm import client as llm_client
from app.llm.ask import answer_question
from app.llm.client import LLMError, LLMNotConfiguredError
from app.llm.limits import AskLimiter, AskLimiterUnavailable, AskLimitExceeded, client_key, get_redis
from app.schemas import (
    AskOut,
    AskRequest,
    GraphOut,
    RepositoryCreate,
    RepositoryCreated,
    RepositoryOut,
    SearchOut,
)
from app.worker.tasks import parse_repository

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/repositories", tags=["repositories"])


def _get_or_404(db: Session, repository_id: int) -> Repository:
    repo = db.get(Repository, repository_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Repository {repository_id} not found.")
    return repo


def _get_ready_or_error(db: Session, repository_id: int) -> Repository:
    repo = _get_or_404(db, repository_id)
    if repo.status != "ready":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Repository is not ready yet (status: {repo.status}).")
    return repo


@router.post("", response_model=RepositoryCreated)
def import_repository(body: RepositoryCreate, db: Session = Depends(get_db)) -> RepositoryCreated:
    try:
        ref = normalize_github_url(body.github_url)
    except InvalidRepositoryUrl as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    try:
        sha = get_latest_commit(ref)
    except GitHubError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc

    repo, should_enqueue = find_or_create_repository(db, ref, sha)
    if should_enqueue:
        try:
            parse_repository.delay(repo.id)
        except Exception as exc:
            logger.exception("Could not enqueue parse_repository(%s)", repo.id)
            mark_failed(db, repo.id, "The job queue is unavailable. Try again shortly.")
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "The job queue is unavailable. Is Redis running?"
            ) from exc
        db.refresh(repo)
    return RepositoryCreated(id=repo.id, status=repo.status)


@router.get("/{repository_id}", response_model=RepositoryOut)
def get_repository(repository_id: int, db: Session = Depends(get_db)) -> Repository:
    return _get_or_404(db, repository_id)


@router.get("/{repository_id}/graph", response_model=GraphOut)
def get_graph(repository_id: int, db: Session = Depends(get_db)) -> GraphOut:
    _get_ready_or_error(db, repository_id)
    return load_graph(db, repository_id)


@router.get("/{repository_id}/search", response_model=SearchOut)
def search(
    repository_id: int,
    q: str = Query(..., max_length=MAX_QUERY_LENGTH, description="Text to find in file paths and names"),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
) -> SearchOut:
    _get_ready_or_error(db, repository_id)
    return search_nodes(db, repository_id, q, limit)


def get_ask_limiter() -> AskLimiter:
    settings = get_settings()
    try:
        client = get_redis(settings)
    except ValueError as exc:  # e.g. REDIS_URL=memory:// in the Redis-less smoke mode
        logger.error("Ask usage limiter: REDIS_URL is not a usable Redis URL (%s)", exc)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Ask is unavailable because its usage limiter needs Redis, and REDIS_URL isn't a redis:// URL.",
        ) from exc
    return AskLimiter(client, settings)


@router.post("/{repository_id}/ask", response_model=AskOut)
def ask(
    repository_id: int,
    body: AskRequest,
    request: Request,
    db: Session = Depends(get_db),
    limiter: AskLimiter = Depends(get_ask_limiter),
) -> AskOut:
    repo = _get_ready_or_error(db, repository_id)
    settings = get_settings()
    # Refuse unconfigured servers before counting usage, so a missing key doesn't eat anyone's quota.
    if not llm_client.is_configured(settings):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, llm_client.not_configured_message(settings))
    try:
        limiter.check_rate(client_key(request.client.host if request.client else None))
        with limiter.slot():
            return answer_question(db, repo, body.question, settings)
    except AskLimitExceeded as exc:
        raise HTTPException(
            exc.status_code, exc.message, headers={"Retry-After": str(exc.retry_after)}
        ) from exc
    except AskLimiterUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, exc.message) from exc
    except LLMNotConfiguredError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, exc.message) from exc
    except LLMError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
