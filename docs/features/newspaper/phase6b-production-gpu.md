# Phase 6B – Production newspaper processing on the project GPU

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

## Server deployment

Use a Linux x86-64 project server with an NVIDIA GPU, a compatible driver, Docker Compose with support for the `!override` merge tag, and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html). Verify `nvidia-smi` on that host. Select `NEWSPAPER_PADDLE_CUDA_INDEX` for the installed driver and pinned Paddle GPU wheel. The existing GPU image defaults to `cu126`. Docker grants the worker one NVIDIA device through its [Compose GPU reservation](https://docs.docker.com/compose/how-tos/gpu-support/).

Use `backend/docker-compose.yml` and `backend/docker-compose.newspaper-production.yml` under the existing EUREKA Compose project name. The root `docker-compose.vps.yml` belongs to the older SAVI application. Preserve and back up the existing database and asset volume before upgrading. Use a private environment file outside the checkout, based on `backend/newspaper-production.env.example`, with the actual database, Redis, Neo4j and API signing credentials. The environment file and the SFTP key must remain private. If the asset volume already exists, ensure it is accessible to UID 1000.

Use a private, randomly generated API signing key of at least 32 characters. The production API rejects the built-in development secret, and the unauthenticated development token endpoint is unavailable. Use URL-safe generated database and Redis passwords for the Compose connection strings. Browser cross-origin access is denied by default when Newspaper is enabled in production. Configure `CORS_ALLOWED_ORIGINS` with exact trusted HTTPS origins only if direct browser access is required.

For SFTP configure the authorized publisher host, port, username and remote directory. Create the private directory specified by `NEWSPAPER_SFTP_SECRET_DIR` with a readable `known_hosts` containing the independently verified host key and an authorized `id_ed25519` private key readable by container UID 1000 (mode 600). Set `NEWSPAPER_SFTP_ENABLED=true` once those are ready. Each complete file uses the existing `publication__edition__YYYY-MM-DD.pdf` or `.zip` convention. The polling interval defaults to 60 seconds. The control worker is the only container with the credentials mount.

Run the following commands **on the GPU project server**. Replace the environment-file path and preserve the existing Compose project name if one has been assigned.

```bash
cd backend
compose() {
  docker compose --env-file /srv/eureka/secrets/newspaper-production.env \
    -f docker-compose.yml -f docker-compose.newspaper-production.yml \
    --profile core --profile app --profile worker --profile newspaper-gpu "$@"
}
compose config --quiet
compose build api newspaper_control newspaper_gpu_worker newspaper_migrate celery_worker celery_beat
compose run --rm --no-deps newspaper_gpu_worker gpu-check
compose up -d
compose ps -a
compose logs --tail 100 newspaper_control newspaper_gpu_worker celery_beat newspaper_migrate
```

The one-shot migration service must exit successfully before the API and newspaper services start. Keep a single Beat instance. The overlay scales the existing CPU newspaper OCR worker to zero. GPU packages and model downloads occur on the server. Persist the asset volume, database and model caches. The first OCR job can require model downloads, so allow the approved model distribution endpoints during initialization. The overlay binds PostgreSQL, Redis, Neo4j and FastAPI published ports to server loopback. Configure the project HTTPS ingress on that host (or on the same private Compose network) to reach the API and accommodate the existing 100 MiB file limit plus multipart overhead.

For the production MCC frontend, set `NEXT_PUBLIC_NEWSPAPER_ENABLED=true` at build time, `NEWSPAPER_INTEGRATION_ENABLED=true` at runtime, and `BACKEND_URL` to the reachable EUREKA API. Keep `NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED=false`. The production identity service must issue a valid backend token to the authenticated officer; the browser pilot used the gated development bridge and production authentication remains an integration dependency.

Before enabling public production access, complete the platform identity review. The legacy Copilot proxy can mint a shared backend token from missing or unsigned identity data if given the backend signing secret. Keep that signing secret out of the frontend until the shared token issuance is secured. The shared MCC demo login, frontend signing-secret fallback, session upgrade and WebAuthn authorization also require the platform owner's production verification. See [local integration acceptance](phase6c-local-acceptance.md) for the local checks and remaining release blockers.

## Acceptance procedure on the project server

1. Upload a new multi-page scanned Marathi newspaper through the officer interface and record its edition UUID.
2. Place another authorized multi-page Marathi newspaper in the configured publisher SFTP feed and allow the scheduled poll to acquire it. Record its edition UUID.
3. Wait for the two editions to enter a terminal state. Inspect queue logs for GPU initialization and successful page jobs.
4. Use an authorized production API bearer token supplied securely in `EUREKA_ACCEPTANCE_BEARER` and the API origin in `EUREKA_ACCEPTANCE_API_URL`. Run the verification script from the checkout on the server or an authorized administration host with `httpx` installed.

   ```bash
   python scripts/verify_newspaper_production.py \
     --direct-edition DIRECT_EDITION_UUID --sftp-edition SFTP_EDITION_UUID \
     --timeout 3600
   ```

   The script validates source type, physical page count, completion, original image bytes and SHA-256, available previews and extracted text for every page. Each scanned acceptance issue must include genuine PaddleOCR output containing Devanagari characters. Native PDF extraction is accepted for pages with usable embedded text.
5. Sign in with a real officer account and open both editions in the reader. Navigate every page, confirm image and Marathi text appear together, and search for known Marathi words from the source newspaper. Compare samples with the original visual page to assess transcription accuracy.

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
