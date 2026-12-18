from celery import Celery

from app.core.config import get_settings

INGEST_QUEUE = "ingest"
ANALYSIS_QUEUE = "analysis"

celery_app = Celery("gitwise", broker=get_settings().redis_url)
celery_app.conf.task_serializer = "json"
celery_app.conf.accept_content = ["json"]
