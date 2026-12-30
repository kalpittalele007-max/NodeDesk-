from __future__ import annotations

import os

from celery import Celery

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

celery_app = Celery("nodedesk", broker=REDIS_URL, backend=REDIS_URL)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_default_queue="nodedesk.default",
    task_routes={"worker.heartbeat": {"queue": "nodedesk.default"}},
    beat_schedule={
        "heartbeat-every-minute": {"task": "worker.heartbeat", "schedule": 60.0},
        "dispatch-outbox-every-10s": {"task": "worker.dispatch_outbox", "schedule": 10.0},
        "rollup-usage-every-10-min": {"task": "worker.rollup_usage", "schedule": 600.0},
        "drain-webhooks-every-30s": {"task": "worker.drain_webhook_events", "schedule": 30.0},
    },
)
