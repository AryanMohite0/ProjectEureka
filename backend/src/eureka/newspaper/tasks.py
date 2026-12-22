"""Isolated Celery tasks for Newspaper outbox dispatch, page processing, lease recovery, and opt-in SFTP pull.

Runs strictly on the dedicated `newspaper_ocr` queue. Preserves lazy loading of heavy OCR/PDF/SFTP
libraries and keeps automatic external SFTP polling disabled by default (`NEWSPAPER_SFTP_ENABLED=false`).
Never imports QUAD ingestion, IRF binding, or Neo4j `outbox_events`.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import socket
import threading
import uuid
from collections import OrderedDict
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app, NEWSPAPER_CONTROL_QUEUE
from eureka.core.config import Settings, get_settings
from eureka.core.database import sync_db_context
from eureka.newspaper.ocr.base import BaseOCREngine, NonRetryableOCRError
from eureka.newspaper.ocr.document_ai import DocumentAIConfig, DocumentAIOCREngine
from eureka.newspaper.ocr.mock import DeterministicMockOCREngine
from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUConfig, PaddleOCRGPUEngine
from eureka.newspaper.pdf_text import NativePDFTextExtractor
from eureka.newspaper.processing import (
    BoundedLeaseRenewer,
    NewspaperOutboxDispatcher,
    NewspaperPageProcessor,
    StaleClaimError,
    recover_expired_leases_and_dispatches,
)
from eureka.newspaper.rendering import (
    NewspaperPageRenderer,
    PDFRenderConfig,
    RenderedPageAsset,
    StaleRenderClaimError,
)
from eureka.newspaper.services import NewspaperAcquisitionService
from eureka.newspaper.sftp_adapter import (
    SFTPConnectionConfig,
    SFTPTransportProtocol,
    poll_sftp_feed,
)
from eureka.newspaper.storage import LocalNewspaperStorage

logger = logging.getLogger("eureka.newspaper.tasks")

SessionContextFactory = Callable[[], AbstractContextManager[Session]]

_MAX_CACHED_OCR_ENGINES = 4
_OCR_ENGINE_CACHE_LOCK = threading.Lock()
_OCR_ENGINE_CACHE: "OrderedDict[Tuple[Any, ...], BaseOCREngine]" = OrderedDict()


def clear_ocr_engine_cache() -> int:
    """Clear worker-process cached OCR engine instances and return the number evicted."""
    with _OCR_ENGINE_CACHE_LOCK:
        count = len(_OCR_ENGINE_CACHE)
        _OCR_ENGINE_CACHE.clear()
        return count


def get_ocr_engine_cache_size() -> int:
    """Return the number of cached OCR engine instances held by the current worker process."""
    with _OCR_ENGINE_CACHE_LOCK:
        return len(_OCR_ENGINE_CACHE)


def _storage_cache_key(storage: Optional[LocalNewspaperStorage]) -> Optional[str]:
    if storage is None:
        return None
    return str(Path(storage.root_dir).resolve())


def _validate_worker_role_for_engine(settings: Settings, engine_id: str) -> None:
    """Enforce fail-closed compatibility for worker role, environment, and OCR engine."""
    is_prod = str(getattr(settings, "ENVIRONMENT", "") or "").strip().lower() == "production"
    if engine_id in ("mock", "deterministic_mock_ocr") and is_prod and settings.NEWSPAPER_PIPELINE_ENABLED:
        raise NonRetryableOCRError(
            "Mock OCR engine is forbidden in ENVIRONMENT=production while NEWSPAPER_PIPELINE_ENABLED=true.",
            error_code="WORKER_MOCK_FORBIDDEN_IN_PRODUCTION",
        )
    raw_role = settings.NEWSPAPER_WORKER_ROLE
    if raw_role is None or not str(raw_role).strip():
        return
    role = str(raw_role).strip().lower()
    if role not in ("non_gpu", "gpu"):
        raise NonRetryableOCRError(
            f"Unsupported NEWSPAPER_WORKER_ROLE={raw_role!r}; expected 'non_gpu' or 'gpu'.",
            error_code="WORKER_ROLE_INVALID",
        )
    if engine_id in ("mock", "deterministic_mock_ocr"):
        if role == "gpu" and settings.NEWSPAPER_PIPELINE_ENABLED:
            raise NonRetryableOCRError(
                "NEWSPAPER_WORKER_ROLE=gpu refuses mock extraction while NEWSPAPER_PIPELINE_ENABLED=true.",
                error_code="WORKER_ROLE_ENGINE_MISMATCH",
            )
    elif engine_id in ("paddleocr_gpu", "paddle_gpu", "paddleocr"):
        if role == "non_gpu":
            raise NonRetryableOCRError(
                "NEWSPAPER_WORKER_ROLE=non_gpu cannot run NEWSPAPER_OCR_ENGINE=paddleocr_gpu.",
                error_code="WORKER_ROLE_ENGINE_MISMATCH",
            )
    elif engine_id in ("document_ai", "google_document_ai"):
        if role == "gpu":
            raise NonRetryableOCRError(
                "NEWSPAPER_WORKER_ROLE=gpu cannot run NEWSPAPER_OCR_ENGINE=document_ai.",
                error_code="WORKER_ROLE_ENGINE_MISMATCH",
            )


def validate_worker_startup_configuration(settings: Settings) -> str:
    """Validate full worker startup compatibility matrix without initializing heavy OCR models.

    Returns the canonical engine identifier when valid; raises NonRetryableOCRError or ValueError
    on incompatible role/engine/environment combinations.
    """
    engine_id = (settings.NEWSPAPER_OCR_ENGINE or "mock").strip().lower()
    canon_map = {
        "mock": "mock",
        "deterministic_mock_ocr": "mock",
        "paddleocr_gpu": "paddleocr_gpu",
        "paddle_gpu": "paddleocr_gpu",
        "paddleocr": "paddleocr_gpu",
        "document_ai": "document_ai",
        "google_document_ai": "document_ai",
    }
    canon = canon_map.get(engine_id)
    if canon is None:
        raise NonRetryableOCRError(
            f"Unsupported NEWSPAPER_OCR_ENGINE={engine_id!r}. Supported values: 'mock', 'paddleocr_gpu', 'document_ai'.",
            error_code="UNSUPPORTED_OCR_ENGINE",
        )
    _validate_worker_role_for_engine(settings, canon)
    if canon == "document_ai" and settings.NEWSPAPER_PIPELINE_ENABLED and not settings.NEWSPAPER_OCR_EXTERNAL_ENABLED:
        raise NonRetryableOCRError(
            "NEWSPAPER_OCR_ENGINE='document_ai' requires NEWSPAPER_OCR_EXTERNAL_ENABLED=true when pipeline is enabled.",
            error_code="EXTERNAL_OCR_DISABLED",
        )
    return canon


def _resolve_ocr_engine(
    settings: Settings,
    storage: Optional[LocalNewspaperStorage] = None,
    *,
    use_cache: bool = True,
) -> BaseOCREngine:
    engine_id = (settings.NEWSPAPER_OCR_ENGINE or "mock").strip().lower()
    _validate_worker_role_for_engine(settings, engine_id)
    if engine_id in ("mock", "deterministic_mock_ocr"):
        return DeterministicMockOCREngine()
    if engine_id in ("paddleocr_gpu", "paddle_gpu", "paddleocr"):
        paddle_cfg = PaddleOCRGPUConfig.from_settings(settings)
        storage_key = _storage_cache_key(storage)
        evidence_key = (
            str(Path(paddle_cfg.evidence_dir).resolve()) if paddle_cfg.evidence_dir is not None else None
        )
        cache_key: Tuple[Any, ...] = (
            os.getpid(),
            "paddleocr_gpu",
            paddle_cfg.det_model_name,
            paddle_cfg.rec_model_name,
            paddle_cfg.lang,
            paddle_cfg.ocr_version,
            paddle_cfg.device,
            paddle_cfg.max_candidates,
            paddle_cfg.tiling_enabled,
            paddle_cfg.tile_trigger_max_side_px,
            paddle_cfg.tile_max_width_px,
            paddle_cfg.tile_max_height_px,
            paddle_cfg.tile_overlap_x_px,
            paddle_cfg.tile_overlap_y_px,
            paddle_cfg.max_tiles_per_page,
            paddle_cfg.save_extraction_evidence,
            evidence_key,
            paddle_cfg.compatible_paddle_prefix,
            paddle_cfg.compatible_paddleocr_prefix,
            paddle_cfg.compatible_paddlex_prefix,
            storage_key,
        )
        if not use_cache:
            return PaddleOCRGPUEngine(config=paddle_cfg, storage=storage, settings=settings)
        with _OCR_ENGINE_CACHE_LOCK:
            cached = _OCR_ENGINE_CACHE.get(cache_key)
            if cached is not None:
                _OCR_ENGINE_CACHE.move_to_end(cache_key)
                return cached
            engine = PaddleOCRGPUEngine(config=paddle_cfg, storage=storage, settings=settings)
            _OCR_ENGINE_CACHE[cache_key] = engine
            while len(_OCR_ENGINE_CACHE) > _MAX_CACHED_OCR_ENGINES:
                _OCR_ENGINE_CACHE.popitem(last=False)
            return engine
    if engine_id in ("document_ai", "google_document_ai"):
        if not settings.NEWSPAPER_OCR_EXTERNAL_ENABLED:
            raise NonRetryableOCRError(
                "NEWSPAPER_OCR_ENGINE='document_ai' requires NEWSPAPER_OCR_EXTERNAL_ENABLED=true.",
                error_code="EXTERNAL_OCR_DISABLED",
            )
        docai_cfg = DocumentAIConfig.from_settings(settings)
        storage_key = _storage_cache_key(storage)
        docai_cache_key: Tuple[Any, ...] = (os.getpid(), "document_ai", docai_cfg, storage_key)
        if not use_cache:
            return DocumentAIOCREngine(config=docai_cfg, storage=storage, settings=settings)
        with _OCR_ENGINE_CACHE_LOCK:
            cached = _OCR_ENGINE_CACHE.get(docai_cache_key)
            if cached is not None:
                _OCR_ENGINE_CACHE.move_to_end(docai_cache_key)
                return cached
            docai_engine = DocumentAIOCREngine(config=docai_cfg, storage=storage, settings=settings)
            _OCR_ENGINE_CACHE[docai_cache_key] = docai_engine
            while len(_OCR_ENGINE_CACHE) > _MAX_CACHED_OCR_ENGINES:
                _OCR_ENGINE_CACHE.popitem(last=False)
            return docai_engine
    raise RuntimeError(
        f"Unsupported NEWSPAPER_OCR_ENGINE={engine_id!r}. Supported values: 'mock', 'paddleocr_gpu', 'document_ai'."
    )


def _resolve_pdf_extractor(settings: Settings) -> Optional[NativePDFTextExtractor]:
    if not settings.NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED:
        return None
    if importlib.util.find_spec("pypdfium2") is None:
        return None
    return NativePDFTextExtractor()


def _resolve_page_renderer(settings: Settings) -> Optional[NewspaperPageRenderer]:
    if not settings.NEWSPAPER_PDF_RENDER_ENABLED:
        return None
    if importlib.util.find_spec("pypdfium2") is None or importlib.util.find_spec("PIL") is None:
        return None
    return NewspaperPageRenderer(config=PDFRenderConfig.from_settings(settings), settings=settings)


def _celery_page_publisher(job, task_id: str) -> str:
    async_res = process_newspaper_page_task.apply_async(
        kwargs={"page_id": str(job.page_id), "job_id": str(job.id)},
        task_id=task_id,
        queue="newspaper_ocr",
    )
    return str(async_res.id)


@celery_app.task(name="eureka.newspaper.tasks.dispatch_newspaper_outbox_task", queue=NEWSPAPER_CONTROL_QUEUE)
def dispatch_newspaper_outbox_task(
    batch_size: Optional[int] = None,
    *,
    session_factory: SessionContextFactory = sync_db_context,
    settings: Optional[Settings] = None,
) -> Dict[str, object]:
    """Poll `newspaper_job_outbox` and publish pending page jobs strictly to `newspaper_ocr`."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled", "dispatched": 0}

    dispatcher = NewspaperOutboxDispatcher()
    with session_factory() as session:
        summary = dispatcher.dispatch_pending_jobs(
            session,
            publisher=_celery_page_publisher,
            settings=cfg,
            batch_size=batch_size,
        )
    return {
        "status": "ok",
        "claimed": summary.claimed_jobs,
        "dispatched": summary.dispatched_jobs,
        "reconciled": summary.reconciled_jobs,
        "deferred": summary.deferred_jobs,
        "requeued_with_backoff": summary.requeued_with_backoff,
        "failed": summary.failed_jobs,
        "task_ids": list(summary.task_ids),
    }


@celery_app.task(
    name="eureka.newspaper.tasks.process_newspaper_page_task",
    queue="newspaper_ocr",
    bind=True,
)
def process_newspaper_page_task(
    self,
    page_id: str,
    job_id: Optional[str] = None,
    *,
    worker_id: Optional[str] = None,
    session_factory: SessionContextFactory = sync_db_context,
    storage: Optional[LocalNewspaperStorage] = None,
    engine: Optional[BaseOCREngine] = None,
    pdf_extractor: Optional[NativePDFTextExtractor] = None,
    renderer: Optional[NewspaperPageRenderer] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, object]:
    """Process one newspaper page safely across short DB transactions (claim, render CAS, extraction CAS)."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled", "page_id": page_id}

    resolved_worker = worker_id or f"{socket.gethostname()}:{os.getpid()}:{getattr(self.request, 'id', 'direct')}"
    parsed_page_id = uuid.UUID(str(page_id))
    parsed_job_id = uuid.UUID(str(job_id)) if job_id else None
    processor = NewspaperPageProcessor()
    store = storage or LocalNewspaperStorage.from_settings(cfg, require_feature_enabled=True)
    ocr_engine = engine or _resolve_ocr_engine(cfg, storage=store)
    resolved_pdf_extractor = pdf_extractor if pdf_extractor is not None else _resolve_pdf_extractor(cfg)
    resolved_renderer = renderer if renderer is not None else _resolve_page_renderer(cfg)

    # Transaction 1: Atomic lease claim (releases row lock before rendering/PDF/OCR execution)
    with session_factory() as claim_session:
        request, claim_token, early_outcome = processor.claim_page(
            claim_session,
            page_id=parsed_page_id,
            worker_id=resolved_worker,
            job_id=parsed_job_id,
            settings=cfg,
        )
    if early_outcome is not None or request is None or claim_token is None:
        # A dispatcher can publish while its short transaction still holds the page
        # lock. A broker delivery must retry that transient collision instead of
        # acknowledging the message and waiting for stale-dispatch recovery.
        if (early_outcome is not None and early_outcome.reason == "concurrent_claim_in_progress"
                and not self.request.called_directly):
            raise self.retry(countdown=min(2 ** self.request.retries, 15), max_retries=5)
        return {
            "status": early_outcome.outcome if early_outcome else "skipped",
            "reason": early_outcome.reason if early_outcome else None,
            "page_id": str(parsed_page_id),
        }

    def _persist_rendered_cb(asset: RenderedPageAsset) -> bool:
        with session_factory() as render_session:
            return processor.persist_rendered_image(
                render_session,
                page_id=request.page_id,
                claim_token=claim_token,
                asset=asset,
            )

    lease_renewer: BoundedLeaseRenewer = processor.make_lease_renewer(
        session_factory,
        page_id=request.page_id,
        claim_token=claim_token,
        lease_seconds=cfg.NEWSPAPER_OCR_LEASE_SECONDS,
        min_interval_seconds=min(30.0, max(1.0, cfg.NEWSPAPER_OCR_LEASE_SECONDS / 6.0)),
    )

    # Isolated execution outside DB locks: render/reuse PNG (persisted independently via CAS), then extract/OCR
    try:
        ocr_result = processor.execute_page_extraction(
            store,
            request,
            ocr_engine,
            pdf_extractor=resolved_pdf_extractor,
            renderer=resolved_renderer,
            on_rendered_asset=_persist_rendered_cb,
            lease_renewer=lease_renewer,
            settings=cfg,
        )
        exec_error: Optional[Exception] = None
    except (StaleClaimError, StaleRenderClaimError) as exc:
        return {
            "status": "stale_claim",
            "reason": str(exc),
            "page_id": str(request.page_id),
            "attempt_count": request.attempt_number,
            "edition_status": None,
        }
    except Exception as exc:
        ocr_result = None
        exec_error = exc

    # Transaction 2: Strict claim_token Compare-And-Swap persistence
    with session_factory() as save_session:
        if exec_error is None and ocr_result is not None:
            outcome = processor.persist_success(
                save_session,
                page_id=request.page_id,
                edition_id=request.edition_id,
                claim_token=claim_token,
                result=ocr_result,
                job_id=parsed_job_id,
            )
        else:
            outcome = processor.persist_failure(
                save_session,
                page_id=request.page_id,
                edition_id=request.edition_id,
                claim_token=claim_token,
                attempt_number=request.attempt_number,
                error=exec_error or RuntimeError("Unknown page processing error"),
                job_id=parsed_job_id,
                settings=cfg,
            )

    return {
        "status": outcome.outcome,
        "reason": outcome.reason,
        "page_id": str(outcome.page_id),
        "attempt_count": outcome.attempt_count,
        "edition_status": outcome.edition_status,
    }


@celery_app.task(name="eureka.newspaper.tasks.recover_newspaper_leases_task", queue=NEWSPAPER_CONTROL_QUEUE)
def recover_newspaper_leases_task(
    *,
    session_factory: SessionContextFactory = sync_db_context,
    settings: Optional[Settings] = None,
) -> Dict[str, int | str]:
    """Sweep expired worker leases and stale unstarted dispatches."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled"}

    with session_factory() as session:
        summary = recover_expired_leases_and_dispatches(session, settings=cfg)
    return {
        "status": "ok",
        "expired_leases_requeued": summary.expired_leases_requeued,
        "expired_leases_failed": summary.expired_leases_failed,
        "stale_dispatches_requeued": summary.stale_dispatches_requeued,
        "stale_dispatches_reconciled": summary.stale_dispatches_reconciled,
        "stale_dispatches_failed": summary.stale_dispatches_failed,
    }


@celery_app.task(name="eureka.newspaper.tasks.poll_newspaper_sftp_task", queue=NEWSPAPER_CONTROL_QUEUE)
def poll_newspaper_sftp_task(
    *,
    session_factory: SessionContextFactory = sync_db_context,
    storage: Optional[LocalNewspaperStorage] = None,
    sftp_config: Optional[SFTPConnectionConfig] = None,
    transport: Optional[SFTPTransportProtocol] = None,
    acquisition_service: Optional[NewspaperAcquisitionService] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, object]:
    """Bounded scheduler-compatible outbound SFTP polling entrypoint (disabled by default)."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled", "reason": "NEWSPAPER_PIPELINE_ENABLED=false", "acquired": 0}
    if not cfg.NEWSPAPER_SFTP_ENABLED:
        return {"status": "disabled", "reason": "NEWSPAPER_SFTP_ENABLED=false", "acquired": 0}

    store = storage or LocalNewspaperStorage.from_settings(cfg, require_feature_enabled=True)
    with session_factory() as session:
        summary = poll_sftp_feed(
            session,
            store,
            config=sftp_config,
            acquisition_service=acquisition_service,
            transport=transport,
            settings=cfg,
        )
    return {
        "status": summary.status,
        "acquired": summary.acquired_count,
        "deduplicated": summary.deduplicated_count,
        "skipped_incomplete": summary.skipped_incomplete_count,
        "failed": summary.failed_count,
        "inspected": summary.inspected_count,
        "total_candidates": summary.total_candidates,
        "disabled_reason": summary.disabled_reason,
    }
