# Deployment Guide

The EUREKA backend supports the same acquisition and reader contracts used during the Phase 5E and Phase 6 pilots. The production Compose overlay enables server-side rendering, native text evaluation and PaddleOCR Marathi GPU processing. Kaggle credentials, the Kaggle coordinator and local OCR inference are unnecessary for this deployment.

## Runtime flow

```mermaid
flowchart TD
    A[Authorized officer upload] --> C[Validated PDF or image ZIP]
    B[Scheduled publisher SFTP pull] --> C
    C --> D[Private assets and PostgreSQL page outbox]
    D --> E[Control worker dispatches jobs]
    E --> F[GPU worker renders and verifies each page]
    F --> G{Usable native PDF text?}
    G -->|Yes| H[Store native text]
    G -->|No| I[PaddleOCR Marathi on server GPU]
    I --> H
    H --> J[Authenticated image and text APIs]
    J --> K[Newspaper reader and search]
```

The API, control worker and GPU worker share one private asset volume. Celery Beat schedules outbox dispatch, stale lease recovery and, when configured, SFTP polling. The control worker consumes `newspaper_control`; the GPU worker consumes `newspaper_ocr` with concurrency one. The GPU worker checks CUDA availability before consuming jobs. Paddle uses the configured Marathi Devanagari recognition model and tiled page processing. Page completion requires a verified rendered image and usable text. If OCR yields no text, the page is flagged as failed and a successfully rendered image remains visible. Large images receive a derived WebP preview when generation succeeds; the original remains available to the reader.

## 1. Inspect the target server

The backend team should use the project's actual server inventory and existing deployment configuration to select the final settings. The repository contains a proposed Linux NVIDIA GPU deployment. The project server has yet to be inspected or tested by the Newspaper development team.

Collect the following on the authorized target server.

```bash
uname -m
cat /etc/os-release
lscpu
free -h
df -h
nvidia-smi
docker version
docker compose version
docker compose ls
docker ps --format '{{.Names}} {{.Image}} {{.Ports}} {{.Status}}'
```

Confirm the GPU model, available VRAM, driver, available disk capacity, whether GPUs are shared, existing PostgreSQL/Redis/Neo4j services and versions, deployment project name, private networking, HTTPS ingress, approved package and model download access, and publisher SFTP and production identity configuration. Record the expected daily edition/page volume and processing window. The team can then determine whether the initial one-GPU worker is sufficient.

## 2. Choose the deployment topology and GPU runtime

Use a Linux x86-64 project server with an NVIDIA GPU, a compatible driver, Docker Compose with support for the `!override` merge tag, and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html). Verify `nvidia-smi` on that host. Select `NEWSPAPER_PADDLE_CUDA_INDEX` for the installed driver and pinned Paddle GPU wheel. The existing GPU image defaults to `cu126`. Docker grants the worker one NVIDIA device through its [Compose GPU reservation](https://docs.docker.com/compose/how-tos/gpu-support/).

Use `backend/docker-compose.yml` and `backend/docker-compose.newspaper-production.yml` under the existing EUREKA Compose project name. The root `docker-compose.vps.yml` belongs to the older SAVI application. Preserve and back up the existing database and asset volume before upgrading. If the project uses externally managed databases or another orchestrator, adapt the service definitions and connection settings consistently for the API, migration service, Beat, general worker, Newspaper control worker and GPU worker. The supplied overlay assumes PostgreSQL, Redis and Neo4j on the Compose network, so verify the topology before applying it to existing infrastructure.

The initial configuration reserves one NVIDIA device, limits dispatched jobs to one globally across uploads and SFTP, processes one page at a time and uses `PP-OCRv5_mobile_det` with `devanagari_PP-OCRv5_mobile_rec` (`mr`). Retain the tested 300 DPI rendering target, 12,000-pixel maximum dimension, 100 million maximum rendered pixels, 10,000 detection candidates and overlapping tiles up to 3,520 × 3,520 pixels with 400-pixel overlap. Tiling activates above a 4,000-pixel page side and is capped at 16 tiles. After acquiring a GPU, verify the actual Paddle runtime with the `gpu-check` command in step 4. Assess throughput and memory usage on representative full-page editions before changing worker concurrency or GPU allocation.

## 3. Configure server environment and acquisition

Create a private environment file outside the checkout from [the environment template](../../../backend/newspaper-production.env.example). For the supplied Compose deployment, the following values must be reviewed or supplied by the backend team.

| Setting | Server-side requirement |
|---|---|
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Actual project database name and credentials, consistent with the existing database |
| `REDIS_PASSWORD`, `NEO4J_PASSWORD` | Actual project service credentials |
| `JWT_SECRET_KEY` | Private production API signing secret |
| `CORS_ALLOWED_ORIGINS` | Empty for the MCC proxy, or exact approved browser origins |
| `NEWSPAPER_PADDLE_CUDA_INDEX` | Wheel index compatible with the actual NVIDIA driver and pinned Paddle version |
| `NEWSPAPER_SFTP_SECRET_DIR` | Existing absolute directory outside Git with restricted access |
| `NEWSPAPER_SFTP_ENABLED` | `true` after the publisher feed and pinned credentials are configured |
| `NEWSPAPER_SFTP_HOST`, `NEWSPAPER_SFTP_PORT`, `NEWSPAPER_SFTP_USERNAME`, `NEWSPAPER_SFTP_REMOTE_DIR` | Approved publisher endpoint and account details |
| `NEWSPAPER_SFTP_POLL_INTERVAL_SECONDS`, `NEWSPAPER_SFTP_MAX_FILES_PER_POLL` | Defaults 60 seconds and 10 files, adjustable to the delivery schedule |

Use the team's approved secret management mechanism. Restrict the environment file to authorized administrators. If the asset volume already exists, ensure it is accessible to UID 1000. Confirm the database and private asset storage are included in backup and restoration procedures.

Use a private, randomly generated API signing key of at least 32 characters. The production API rejects the built-in development secret, and the unauthenticated development token endpoint is unavailable. Use URL-safe generated database and Redis passwords for the Compose connection strings. Browser cross-origin access is denied by default when Newspaper is enabled in production. Configure `CORS_ALLOWED_ORIGINS` with exact trusted HTTPS origins only if direct browser access is required.

For SFTP configure the authorized publisher host, port, username and remote directory. Create the private directory specified by `NEWSPAPER_SFTP_SECRET_DIR` with a readable `known_hosts` containing the independently verified host key and an authorized `id_ed25519` private key readable by container UID 1000 (mode 600). Set `NEWSPAPER_SFTP_ENABLED=true` once those are ready. Each complete file uses the existing `publication__edition__YYYY-MM-DD.pdf` or `.zip` convention. The polling interval defaults to 60 seconds. The control worker is the only container with the credentials mount.

The credentials directory must exist even when scheduled SFTP is disabled because the overlay mounts it explicitly. Configure the publisher's final delivery naming or its manifest sidecar contract. For example, `lokmat__mumbai-city__2026-12-13.pdf` and `loksatta__pune__2026-12-13.zip` represent separate issues. The officer upload form provides publication, edition region and date explicitly. The same acquisition pipeline validates both sources, records edition identity and hashes, and creates a job per physical page. The direct-upload form supports five canonical publications and accepts multiple regional edition files, with publication, region and issue date confirmed for each file. The officer may choose a common earliest processing time; files are registered separately and PostgreSQL retains the scheduled and waiting jobs. SFTP polling is independently configurable and feeds the same capacity-limited queue. A selected start time is an eligibility time, with actual completion dependent on the backlog and GPU throughput.

### Hardware-aware OCR performance configuration

The GPU deployment uses adaptive resource selection by default. The `newspaper_resource_probe` service reads the effective CPU affinity and cgroup CPU quota, available and total memory in the container environment, and the assigned NVIDIA GPU's VRAM and temperature without loading an OCR model. It atomically writes a private resource plan to the shared newspaper asset volume. Beat and the control, render, reconstruction and GPU workers read this common initial plan before starting. The GPU worker also checks its actual assigned device. On Windows Docker Desktop the probe measures the Linux/WSL2 resource allowance, which can be smaller than the laptop's physical RAM. The same procedure works on the Linux project server.

The plan automatically selects bounded CPU worker counts, rendering and reconstruction buffers and GPU batch settings. With less than 10 GiB of effective RAM, or less than 7 GiB of available RAM at startup, the plan retains inline rendering/reconstruction and a single GPU worker to reserve memory. Larger systems may select CPU parallelism and larger eligible batches. GPU recognition batch size is fixed when the model is initialized, while tile grouping can shrink between pages based on VRAM, system RAM and temperature, and its in-memory ceiling is reduced after a GPU allocation error. Worker process counts are selected at startup to avoid restarting or duplicating models during active processing. The existing GPU queue remains limited to one inference page across all acquisition sources.

```dotenv
NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED=true
NEWSPAPER_ADAPTIVE_MAX_TILE_BATCH=2
NEWSPAPER_ADAPTIVE_MAX_RECOGNITION_BATCH=4
NEWSPAPER_ADAPTIVE_GPU_MAX_TEMP_C=82
NEWSPAPER_ADAPTIVE_RECHECK_SECONDS=30
```

These are safety ceilings and starting policy values, not measured optimal settings. The adaptive policy uses admission checks during dispatch and before CPU stages, GPU initialization and between tile groups. Low RAM, high CPU load, missing GPU telemetry or thermal pressure pause new work. A pressure-stopped page is durably requeued without consuming an OCR attempt, retaining its verified image. A page may need to repeat interrupted inference. A GPU kernel or model initialization already running cannot be interrupted instantaneously by the application guard. Inspect `resource_wait` logs for the reason. If the machine lacks sufficient headroom, allow it to cool or increase its available resources. Do not treat repeated resource waits as corrupted newspaper data.

For a larger validated GPU, raise batch ceilings only after a representative benchmark and Marathi quality comparison. PaddleOCR 3.4.1 accepts image lists and supports text-recognition batching ([OCR pipeline documentation](https://www.paddleocr.ai/v3.4.1/en/version3.x/pipeline_usage/OCR.html)). The adaptive policy preserves existing rendering DPI, tile dimensions and overlap, model identities, and text acceptance thresholds. CPU reconstruction receives bounded private outbox data (8 MiB serialized threshold), and terminal reconstruction jobs clear the transient data. Oversized output uses inline reconstruction. No migration is required.

For a manual benchmark or a deployment that needs fixed settings, set `NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED=false` and configure these values in the private environment. The GPU profile starts the two optional CPU services, which idle without creating Celery worker pools when disabled.

```dotenv
NEWSPAPER_RENDER_PREFETCH_PAGES=1
NEWSPAPER_RENDER_CONCURRENCY=1
NEWSPAPER_RECONSTRUCTION_BACKLOG=2
NEWSPAPER_RECONSTRUCTION_CONCURRENCY=1
NEWSPAPER_PADDLE_TILE_BATCH_SIZE=1
NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE=0
```

Before changing hardware or settings, allow active stages to finish and recreate the resource probe, Beat and newspaper workers so the new plan is applied consistently. Retain the database and shared asset volume. The Beat and reconstruction worker can drain already committed reconstruction jobs even when the new plan selects inline processing. For a fixed manual deployment, first verify no `PENDING` jobs of type `PAGE_RECONSTRUCT` remain.

#### Local benchmark checkpoint

The December 23 laptop baseline used the 26-page Maharashtra Times edition, with 25 warm task executions totaling 965.53 seconds (38.62 seconds/page, 1.55 pages/minute). OCR plus reconstruction accounted for 749.55 seconds. The remaining 215.98 seconds included rendering, native-text checks, previews and task overhead. A scheduling simulation assuming 70% of that overhead could overlap predicted 822.35 seconds and 1.82 pages/minute, without modelling broker polling, contention or extra serialization. It is an illustrative estimate, not measured optimized throughput.

The approved isolated single-page benchmark used the cached models and the same PDF at 300 DPI. Rendering completed in 4.33 seconds at 4,125 × 6,438 pixels, the native-text check took 0.10 seconds and rejected the embedded text, and model initialization took 28.04 seconds. The run stopped deliberately at 1.14 GiB available WSL memory during inference (GPU temperature 80°C, before the 82°C cutoff). It did not report an OOM kill. The original worker was restored and no stored data changed. No completed optimized GPU throughput or accuracy result was obtained. The laptop probe reported 12 CPU threads, about 7.6 GiB effective WSL RAM and 4 GiB GPU VRAM, supporting the conservative inline profile and the new cold-model memory admission check.

Repeat the baseline and optimized runs on actual target hardware using the same pages, recording warm throughput, per-stage timings, CPU/RAM, GPU/VRAM and temperature, failures, completed image/text counts and extracted-text equality. The read-only `scripts/newspaper_single_page_benchmark.py` can measure separate stages for one known PDF page using verified source checksum and cached models. It does not register an edition or persist its text. Use a separately monitored, resource-limited process for real hardware testing.

#### Adaptive laptop validation

On December 24, the local Compose stack selected inline processing and one tile per call. An officer upload and a simulated SFTP delivery each produced a verified page image and 334 characters of native text. The reader returned an exact search match for the feed. Scheduled SFTP polling remained disabled.

A separate one-page Marathi scan rendered successfully and entered `RESOURCE_WAIT` with zero OCR attempts because available RAM was below the cold-model reserve. Temporarily stopping the idle general Celery worker and Neo4j increased available memory to approximately 5.7 GiB. The scheduled retry completed on its first OCR attempt with one tile in 28.34 seconds of inference. The reader showed the page and an exact match for मराठी बातमी. The GPU worker was restarted to release model memory before restoring the other services. All 26 original pages and three synthetic test pages remained complete. This small scan validates recovery and search. A full-size throughput comparison still requires a separate benchmark.

## 4. Build and start the backend services

Run the following commands **on the GPU project server** after reviewing the existing services, backing up persistent data, and supplying the actual server environment. Replace the environment-file path and use the existing Compose project name if one has been assigned (for example by setting `COMPOSE_PROJECT_NAME` before invoking the function).

```bash
cd backend
compose() {
  docker compose --env-file /srv/eureka/secrets/newspaper-production.env \
    -f docker-compose.yml -f docker-compose.newspaper-production.yml \
    --profile core --profile app --profile worker --profile newspaper-gpu "$@"
}
compose config --quiet
compose build api newspaper_resource_probe newspaper_control newspaper_render newspaper_reconstruct newspaper_gpu_worker newspaper_migrate celery_worker celery_beat
compose run --rm --no-deps newspaper_gpu_worker gpu-check
compose up -d
compose ps -a
compose logs --tail 100 newspaper_resource_probe newspaper_control newspaper_gpu_worker celery_beat newspaper_migrate
```

The one-shot migration service must exit successfully before the API and newspaper services start. Keep a single Beat instance. The overlay scales the existing CPU newspaper OCR worker to zero. GPU packages and model downloads occur on the server. Persist the asset volume, database and model caches. The first OCR job can require model downloads, so allow the approved model distribution endpoints during initialization. The overlay binds PostgreSQL, Redis, Neo4j and FastAPI published ports to server loopback. Configure the project HTTPS ingress on that host (or on the same private Compose network) to reach the API and accommodate the existing 100 MiB file limit plus multipart overhead.

Check service health and the migration revision before enabling acquisition.

```bash
compose ps -a
compose exec -T api alembic current
curl --fail --silent --show-error http://127.0.0.1:8000/api/v1/health
compose exec -T newspaper_control celery -A eureka.core.celery_app.celery_app inspect active_queues --timeout=10
```

Use the actual API port if it differs from 8000. Confirm the migration is at the checkout's Alembic head, PostgreSQL and Redis are reachable, Beat is sending dispatch and recovery tasks, the control worker listens on `newspaper_control`, and the GPU worker listens on `newspaper_ocr`. Check GPU startup logs for the CUDA device confirmation and review any error before submitting real newspapers. Test SFTP with a controlled authorized feed and verify that the expected host key is accepted.

## 5. Configure MCC and production authentication

For the production MCC frontend, set `NEXT_PUBLIC_NEWSPAPER_ENABLED=true` at build time, `NEWSPAPER_INTEGRATION_ENABLED=true` at runtime, and `BACKEND_URL` to the reachable EUREKA API. Keep `NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED=false`. The production identity service must issue a valid backend token to the authenticated officer; the browser pilot used the gated development bridge and production authentication remains an integration dependency.

Before enabling public production access, complete the platform identity review. The legacy Copilot proxy can mint a shared backend token from missing or unsigned identity data if given the backend signing secret. Keep that signing secret out of the frontend until the shared token issuance is secured. The shared MCC demo login, frontend signing-secret fallback, session upgrade and WebAuthn authorization also require the platform owner's production verification. See [local integration acceptance](phase6c-local-acceptance.md) for the local checks and remaining release blockers.

The backend team should coordinate with the frontend and identity owners to validate the token issuer and required officer role and district claims. The Newspaper upload and retry operations currently require DG State Admin authorization. District Collector and DIO Desk accounts may read and search the editions in their assigned district. Test the expected permissions using authenticated sessions issued by the approved identity system. The API signing secret belongs in the authorized issuer/backend secret store.

## 6. Acceptance procedure on the project server

1. Upload a new multi-page scanned Marathi newspaper through the officer interface and record its edition UUID.
2. Place another authorized multi-page Marathi newspaper in the configured publisher SFTP feed and allow the scheduled poll to acquire it. Record its edition UUID.
3. Wait for the two editions to enter a terminal state. Inspect queue logs for GPU initialization and successful page jobs.
4. Use an authorized production API bearer token supplied securely in `EUREKA_ACCEPTANCE_BEARER` and the API origin in `EUREKA_ACCEPTANCE_API_URL`. Run the verification script from `backend/` in the checkout on the server or an authorized administration host with `httpx` installed. The API URL must be the origin, such as `https://your-approved-api-host`, because the script supplies its `/api/v1/newspaper` path. The two UUIDs are the registered edition IDs returned by the upload and edition listing APIs.

   ```bash
   python scripts/verify_newspaper_production.py \
     --direct-edition DIRECT_EDITION_UUID --sftp-edition SFTP_EDITION_UUID \
     --timeout 3600
   ```

   The script validates source type, physical page count, completion, original image bytes and SHA-256, available previews and extracted text for every page. Each scanned acceptance issue must include genuine PaddleOCR output containing Devanagari characters. Native PDF extraction is accepted for pages with usable embedded text.
5. Sign in with a real officer account and open both editions in the reader. Navigate every page, confirm image and Marathi text appear together, and search for known Marathi words from the source newspaper. Compare samples with the original visual page to assess transcription accuracy.
6. Repeat acquisition with the same issue to confirm that duplicates create no new page jobs. Verify that a temporary worker or broker interruption recovers safely in staging, that a failed OCR page retains its rendered image, and that authorized retry works. Verify that unauthorized and out-of-district requests are rejected.
7. Run a representative batch of regional newspaper editions to measure queue latency, pages per minute, GPU memory, render/storage usage and end-to-end completion time. Record the result and actual infrastructure settings before agreeing a production processing window.

## 7. Operational checks and recovery

| Symptom | Check and response |
|---|---|
| GPU worker exits at startup | Inspect GPU driver, container GPU access and the Paddle wheel selection. Repeat `gpu-check` after correcting the runtime. |
| Edition stays queued | Check Redis, the Beat schedule, the control queue and worker readiness. Verify the shared database and asset volume, and inspect the outbox and lease state. |
| SFTP receipt is missing | Check schedule enablement, file stability and naming/manifest validation, publisher reachability, permissions and pinned host identity. |
| Reader returns missing image or text | Check the edition/page status, shared asset volume integrity, worker logs and API permissions. |
| API or MCC rejects login | Verify real backend token issuance, expiration, role and district claims, frontend proxy configuration and identity integration. |

Keep the database, original files, rendered images and model caches persistent throughout upgrades. If the Newspaper service must be paused, stop the dedicated Newspaper workers and disable its scheduled acquisition/feature flags in the deployment configuration as appropriate. Coordinate service changes with the team operating the shared backend and keep a single Beat scheduler. Use the existing team's rollback and backup recovery procedures for schema or application changes. Preserve the existing persistent volumes and data during rollback.

## 8. Deployment handover evidence

Record the deployed commit, environment and runtime versions, selected CUDA wheel, GPU model and VRAM, Compose validation and migration result, service health, acceptance edition IDs and page counts, verified images and extracted text, frontend role/search checks, measured throughput and any remaining blocker. Share sanitized logs and test results with the project team. Keep actual secrets and private newspaper content in their approved systems.

## Preparation evidence

The five local Phase 6B tests passed, including PostgreSQL-backed acceptance for PDF and ZIP officer uploads and simulated SFTP. Across four editions, eight physical pages were rendered or materialized as verified images and served through authenticated API endpoints with synthetic Marathi text from an injected engine. GPU configuration guards, control queue scheduling and missing-render rejection were also tested. Compose configuration was validated with non-secret test values. Of 37 existing worker, rendering, SFTP and preview regression tests, 36 passed; the optional Document AI import check failed because `google.cloud.documentai` is absent from the local environment. No PaddleOCR inference ran locally. The live project GPU, actual publisher SFTP and production officer session still require server acceptance.

## Repository checkpoint

The development work is preserved on `feature/newspaper-ingestion-ocr` in the following local commits.

| Commit | Content |
|---|---|
| `3c05812` | Backend image delivery, processing, production GPU deployment and acceptance tests |
| `a2f3337` | Development pilot orchestration, remote GPU packaging and verified result import |
| `508003a` | MCC reader, search, clipping, officer operations and frontend tests |

At this checkpoint, a fresh run passed 54 newspaper frontend tests and 20 focused backend pilot and operations tests. The production deployment and server acceptance are deferred until project-server access is available. The private runtime assets, credentials, GPU results and database remain in their existing workstation locations outside Git.

The subsequent [local integration and security acceptance](phase6c-local-acceptance.md) records the broader regression suite, including the real PostgreSQL/Redis/Celery workflow and security hardening. Use those results as the local baseline for server acceptance.

## Handover prompt for the backend team

Copy the following prompt into the team's own development assistant while it has access to the EUREKA checkout and the authorized project-server environment.

> We need to deploy the EUREKA Newspaper module on our actual project server, using the server's dedicated NVIDIA GPU for automatic Marathi PaddleOCR. Read `docs/features/newspaper/deployment-guide.md`, `docs/features/newspaper/phase6c-local-acceptance.md`, `backend/docker-compose.yml`, `backend/docker-compose.newspaper-production.yml`, `backend/newspaper-production.env.example`, `backend/Dockerfile.newspaper-gpu-worker`, `backend/src/eureka/newspaper/production_worker.py` and `backend/scripts/verify_newspaper_production.py`.
>
> First inspect our server hardware, OS, available GPU and VRAM, NVIDIA driver and container runtime, existing databases, Redis, Neo4j, EUREKA deployment project, persistent storage, network ingress, publisher SFTP and official authentication configuration. Use our actual infrastructure and approved secret store to finalize the configuration. Preserve existing deployment data, service dependencies and project conventions, and back up the persistent database and assets before changes. Keep credentials outside Git and assistant logs.
>
> Adapt the supplied Compose overlay or our existing orchestrator as needed. Verify Paddle GPU runtime compatibility with `gpu-check`, retain the tested Marathi OCR and rendering parameters, configure the shared private asset storage, run Alembic migrations, and start the API, control worker, GPU worker and single Celery Beat scheduler. Configure scheduled SFTP acquisition using verified host identity and authorized publisher credentials. Keep OCR on the project GPU, with external OCR and CPU fallback disabled. Validate API health, queue routing, service startup, migration revision, persistence and HTTPS connectivity.
>
> Coordinate MCC feature flags and real officer authentication with the frontend and identity owners. Resolve the outstanding shared authentication issues before public production exposure. Upload a new scanned Marathi issue as an authorized officer and acquire another issue through the scheduled SFTP feed. Verify all physical pages render, PaddleOCR extracts Marathi text on the server GPU, the text is imported automatically, and both editions appear and are searchable in MCC. Run `backend/scripts/verify_newspaper_production.py` with the two edition UUIDs and an approved API session. Exercise duplicate handling, retry/recovery and district authorization, and measure GPU and processing throughput using representative authorized regional editions.
>
> Deliver the finalized server configuration and sanitized acceptance evidence, including exact commit, GPU/driver/CUDA selection, services and migrations, both edition results, page counts, rendering and text integrity, Marathi search, authorization checks, performance observations, and any remaining deployment blockers. Keep Git changes scoped and reviewable, and coordinate any shared-platform changes with their owners.
