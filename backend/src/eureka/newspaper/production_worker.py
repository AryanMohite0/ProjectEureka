"""Entrypoints for the dedicated production Newspaper workers."""
from __future__ import annotations

import os
from pathlib import Path
import sys

from eureka.core.config import Settings, get_settings


def validate_configuration(settings: Settings, mode: str) -> None:
    if mode not in {"gpu", "control"} or settings.NEWSPAPER_WORKER_ROLE != mode:
        raise RuntimeError("Worker role must match its dedicated queue")
    if not settings.NEWSPAPER_PIPELINE_ENABLED or not settings.newspaper_is_configured_safely:
        raise RuntimeError("Newspaper pipeline is disabled or misconfigured")
    if not settings.NEWSPAPER_CONTROL_QUEUE_ENABLED:
        raise RuntimeError("Production requires the separate newspaper control queue")
    if not settings.NEWSPAPER_PDF_RENDER_ENABLED or not settings.NEWSPAPER_REQUIRE_RENDERED_IMAGE:
        raise RuntimeError("Production requires verified page rendering")
    if settings.NEWSPAPER_OCR_EXTERNAL_ENABLED:
        raise RuntimeError("Production newspaper processing must remain on the server")
    storage = Path(settings.NEWSPAPER_STORAGE_ROOT)
    if not storage.is_dir() or not os.access(storage, os.R_OK | os.W_OK):
        raise RuntimeError("Shared newspaper asset directory is not writable")

    if mode == "gpu":
        from eureka.newspaper.tasks import validate_worker_startup_configuration
        if validate_worker_startup_configuration(settings) != "paddleocr_gpu":
            raise RuntimeError("GPU worker requires PaddleOCR GPU")
    elif settings.NEWSPAPER_SFTP_ENABLED:
        from eureka.newspaper.sftp_adapter import SFTPConnectionConfig
        config = SFTPConnectionConfig.from_settings(settings)
        if not config.private_key_path or not Path(config.private_key_path).is_file():
            raise RuntimeError("Production SFTP requires a mounted private key")
        if config.known_hosts_path and not Path(config.known_hosts_path).is_file():
            raise RuntimeError("SFTP known_hosts file is missing")
        if not (config.known_hosts_path or config.host_key_fingerprint):
            raise RuntimeError("SFTP requires a pinned server host key")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Specify gpu, control, or gpu-check")
    mode = sys.argv[1]
    settings = get_settings()
    worker_mode = "gpu" if mode == "gpu-check" else mode
    validate_configuration(settings, worker_mode)
    if worker_mode == "gpu":
        from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUConfig, PaddleOCRGPUEngine
        runtime = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig.from_settings(settings)).verify_gpu_runtime()
        print(f"Paddle GPU ready: {runtime.active_device}, devices={runtime.gpu_count}", flush=True)
    if mode == "gpu-check":
        return
    queue = "newspaper_ocr" if mode == "gpu" else "newspaper_control"
    # exec replaces the preflight process before Celery forks any worker child.
    argv = ["celery", "-A", "eureka.core.celery_app.celery_app", "worker", "--loglevel=info",
            "-c", "1", "--prefetch-multiplier=1", "-Q", queue]
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main()
