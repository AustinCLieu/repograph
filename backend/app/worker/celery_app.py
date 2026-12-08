import logging

from celery import Celery
from celery.signals import worker_ready

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

celery_app = Celery("repograph", broker=settings.redis_url, include=["app.worker.tasks"])
celery_app.conf.update(
    task_ignore_result=True,  # no result backend: status lives in Postgres
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_time_limit=600,
    task_soft_time_limit=570,  # leaves time to mark the repository failed before the hard kill
    worker_concurrency=2,
    broker_connection_retry_on_startup=True,
    task_always_eager=settings.celery_task_always_eager,
)


def recover_on_startup() -> None:
    """Fail rows a dead worker left in `parsing`, and re-enqueue `pending` rows whose queue message may
    have been lost. Re-enqueueing is safe: the task atomically claims a row, so duplicates are no-ops."""
    from app.db.models import Base
    from app.db.repositories import fail_stuck_parsing, pending_repository_ids
    from app.db.session import SessionLocal, engine
    from app.worker.tasks import parse_repository

    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        count = fail_stuck_parsing(db)
        pending = pending_repository_ids(db)
    if count:
        logger.warning("Marked %d repositories stuck in 'parsing' as failed.", count)
    for repo_id in pending:
        parse_repository.delay(repo_id)
    if pending:
        logger.info("Re-enqueued %d pending repositories: %s", len(pending), pending)


@worker_ready.connect
def _on_worker_ready(**_: object) -> None:
    recover_on_startup()
