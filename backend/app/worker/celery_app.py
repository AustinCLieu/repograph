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


@worker_ready.connect
def _on_worker_ready(**_: object) -> None:
    from app.db.models import Base
    from app.db.repositories import fail_stuck_parsing
    from app.db.session import SessionLocal, engine

    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        count = fail_stuck_parsing(db)
    if count:
        logger.warning("Marked %d repositories stuck in 'parsing' as failed.", count)
