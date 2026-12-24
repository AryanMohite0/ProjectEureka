"""Celery application instance configuration for Project EUREKA."""

import os
from celery import Celery
from kombu import Exchange, Queue

from eureka.core.config import get_settings

settings = get_settings()

# Redis runs on 127.0.0.1 locally, or the docker service name 'redis' if running inside the network
REDIS_HOST = os.environ.get("REDIS_HOST", "127.0.0.1")
REDIS_PORT = os.environ.get("REDIS_PORT", "6379")
BROKER_URL = os.environ.get("CELERY_BROKER_URL", f"redis://{REDIS_HOST}:{REDIS_PORT}/0")
BACKEND_URL = os.environ.get("CELERY_RESULT_BACKEND", f"redis://{REDIS_HOST}:{REDIS_PORT}/1")

celery_app = Celery(
    "eureka_workers",
    broker=BROKER_URL,
    backend=BACKEND_URL,
    include=[
        "eureka.workers.ingestion_tasks",
        "eureka.workers.neo4j_tasks",
        "eureka.quad_ingestion.tasks",
        "eureka.irf_binding.binding_tasks",
        "eureka.processor.muril_tasks",
        "eureka.scoring.scoring_tasks",
        "eureka.conclusion.outbox_worker",
        "eureka.tasks.quad_tasks",
        "eureka.tasks.irf_tasks",
        "eureka.tasks.scoring_tasks",
        "eureka.tasks.outbox_tasks",
        "eureka.workers.extraction_tasks",
        "eureka.newspaper.tasks",
    ],
)

# Queues and exchanges configuration
default_exchange = Exchange("default", type="direct")
quad_exchange = Exchange("quad_ingestion", type="direct")
irf_exchange = Exchange("irf_binding", type="direct")
processor_exchange = Exchange("processor", type="direct")
outbox_exchange = Exchange("outbox", type="direct")
newspaper_exchange = Exchange("newspaper_ocr", type="direct")
NEWSPAPER_CONTROL_QUEUE = "newspaper_control" if settings.NEWSPAPER_CONTROL_QUEUE_ENABLED else "newspaper_ocr"

celery_app.conf.task_queues = (
    Queue("default", default_exchange, routing_key="default"),
    Queue("quad_ingestion", quad_exchange, routing_key="quad_ingestion"),
    Queue("irf_binding", irf_exchange, routing_key="irf_binding"),
    Queue("processor", processor_exchange, routing_key="processor"),
    Queue("outbox", outbox_exchange, routing_key="outbox"),
    Queue("newspaper_ocr", newspaper_exchange, routing_key="newspaper_ocr"),
    Queue("newspaper_control", Exchange("newspaper_control", type="direct"), routing_key="newspaper_control"),
    Queue("newspaper_render", Exchange("newspaper_render", type="direct"), routing_key="newspaper_render"),
    Queue("newspaper_reconstruct", Exchange("newspaper_reconstruct", type="direct"), routing_key="newspaper_reconstruct"),
)

celery_app.conf.task_default_queue = "default"
celery_app.conf.task_default_exchange = "default"
celery_app.conf.task_default_routing_key = "default"

# Task routing
celery_app.conf.task_routes = {
    "eureka.workers.ingestion_tasks.*": {"queue": "default", "routing_key": "default"},
    "eureka.workers.neo4j_tasks.*": {"queue": "default", "routing_key": "default"},
    "eureka.quad_ingestion.tasks.*": {"queue": "quad_ingestion", "routing_key": "quad_ingestion"},
    "eureka.tasks.quad_tasks.*": {"queue": "quad_ingestion", "routing_key": "quad_ingestion"},
    "eureka.irf_binding.binding_tasks.*": {"queue": "irf_binding", "routing_key": "irf_binding"},
    "eureka.tasks.irf_tasks.*": {"queue": "irf_binding", "routing_key": "irf_binding"},
    "eureka.processor.muril_tasks.*": {"queue": "processor", "routing_key": "processor"},
    "eureka.scoring.scoring_tasks.*": {"queue": "processor", "routing_key": "processor"},
    "eureka.tasks.scoring_tasks.*": {"queue": "processor", "routing_key": "processor"},
    "eureka.conclusion.outbox_worker.*": {"queue": "outbox", "routing_key": "outbox"},
    "eureka.tasks.outbox_tasks.*": {"queue": "outbox", "routing_key": "outbox"},
    "eureka.workers.extraction_tasks.*": {"queue": "processor", "routing_key": "processor"},
    "eureka.newspaper.tasks.dispatch_newspaper_outbox_task": {"queue": NEWSPAPER_CONTROL_QUEUE},
    "eureka.newspaper.tasks.recover_newspaper_leases_task": {"queue": NEWSPAPER_CONTROL_QUEUE},
    "eureka.newspaper.tasks.poll_newspaper_sftp_task": {"queue": NEWSPAPER_CONTROL_QUEUE},
    "eureka.newspaper.tasks.prepare_newspaper_page_task": {"queue": "newspaper_render"},
    "eureka.newspaper.tasks.reconstruct_newspaper_page_task": {"queue": "newspaper_reconstruct"},
    "eureka.newspaper.tasks.*": {"queue": "newspaper_ocr", "routing_key": "newspaper_ocr"},
}

# General worker settings
celery_app.conf.update(
    task_always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
    task_eager_propagates=True,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,               # Idempotent task design - ack after processing
    task_reject_on_worker_lost=True,   # Re-queue on worker crash
    worker_prefetch_multiplier=4,      # Optimize for high-throughput chunk processing
    broker_connection_retry_on_startup=True,
)

# Periodic schedule (Celery Beat)
celery_app.conf.beat_schedule = {
    "poll-outbox-events-every-5s": {
        "task": "eureka.conclusion.outbox_worker.process_outbox_events_task",
        "schedule": float(settings.OUTBOX_POLL_INTERVAL_SECONDS),
        "options": {"queue": "outbox"},
    },
    "calculate-100-point-index-every-15m": {
        "task": "eureka.scoring.scoring_tasks.calculate_composite_index_task",
        "schedule": 900.0,  # 15 minutes
        "options": {"queue": "processor"},
    },
    "dispatch-newspaper-outbox-every-5s": {
        "task": "eureka.newspaper.tasks.dispatch_newspaper_outbox_task",
        "schedule": float(settings.NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS),
        "options": {"queue": NEWSPAPER_CONTROL_QUEUE, "expires": float(settings.NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS) * 2},
    },
    "recover-newspaper-leases-every-30s": {
        "task": "eureka.newspaper.tasks.recover_newspaper_leases_task",
        "schedule": 30.0,
        "options": {"queue": NEWSPAPER_CONTROL_QUEUE, "expires": 60},
    },
}

if settings.NEWSPAPER_PIPELINE_ENABLED and settings.NEWSPAPER_RENDER_PREFETCH_PAGES:
    for slot in range(settings.NEWSPAPER_RENDER_CONCURRENCY):
        celery_app.conf.beat_schedule[f"prepare-newspaper-page-{slot}"] = {
            "task": "eureka.newspaper.tasks.prepare_newspaper_page_task",
            "schedule": float(settings.NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS),
            "options": {"queue": "newspaper_render", "expires": float(settings.NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS) * 2},
        }

if settings.NEWSPAPER_PIPELINE_ENABLED and (settings.NEWSPAPER_RECONSTRUCTION_BACKLOG or settings.NEWSPAPER_RECONSTRUCTION_DRAIN_ONLY):
    for slot in range(settings.NEWSPAPER_RECONSTRUCTION_CONCURRENCY):
        celery_app.conf.beat_schedule[f"reconstruct-newspaper-page-{slot}"] = {
            "task": "eureka.newspaper.tasks.reconstruct_newspaper_page_task",
            "schedule": float(settings.NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS),
            "options": {"queue": "newspaper_reconstruct", "expires": float(settings.NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS) * 2},
        }

if settings.NEWSPAPER_PIPELINE_ENABLED and settings.NEWSPAPER_SFTP_ENABLED:
    celery_app.conf.beat_schedule["poll-newspaper-sftp"] = {
        "task": "eureka.newspaper.tasks.poll_newspaper_sftp_task",
        "schedule": float(settings.NEWSPAPER_SFTP_POLL_INTERVAL_SECONDS),
        "options": {"queue": NEWSPAPER_CONTROL_QUEUE,
                    "expires": float(settings.NEWSPAPER_SFTP_POLL_INTERVAL_SECONDS) * 2},
    }
