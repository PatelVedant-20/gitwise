from celery import Celery
from celery.signals import setup_logging

from app.core.config import get_settings
from app.core.logging import configure_logging

INGEST_QUEUE = "ingest"
ANALYSIS_QUEUE = "analysis"

celery_app = Celery(
    "gitwise",
    broker=get_settings().redis_url,
    # Task modules the worker imports at start. The API never imports them.
    include=["app.workers.tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    # Job state lives in Postgres, so results are not stored.
    task_ignore_result=True,
    # Acknowledge after the task finishes, so a worker that dies mid-task gets it
    # redelivered (ADR-0002). Tasks must therefore be idempotent.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # Take one task at a time: ingestion jobs are long and uneven.
    worker_prefetch_multiplier=1,
    task_default_queue=INGEST_QUEUE,
    task_queues={INGEST_QUEUE: {}, ANALYSIS_QUEUE: {}},
    task_routes={
        "ingest_repo": {"queue": INGEST_QUEUE},
        "analyze_repo": {"queue": ANALYSIS_QUEUE},
    },
    broker_connection_retry_on_startup=True,
    # Redis redelivers unacknowledged tasks after this long. It must exceed the longest task.
    broker_transport_options={"visibility_timeout": 3600},
    worker_hijack_root_logger=False,
)


@setup_logging.connect  # type: ignore[untyped-decorator]
def _use_json_logging(**_: object) -> None:
    configure_logging()
