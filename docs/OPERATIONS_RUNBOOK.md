# Edufeedia Operations Runbook

## 1. Automated Backups & Verified Restoration
- Run a backup: `docker compose -f docker-compose.yml -f docker-compose.scale.yml --profile backup run --rm backup`
- Offsite storage: set `BACKUP_S3_URI` (e.g. `s3://bucket/edufeedia`) and install/authenticate AWS CLI inside the backup runner or enable managed PITR backups on RDS/Supabase/Render Postgres.
- Verify a backup (restores into an isolated scratch DB, checks SHA-256 checksum, Alembic version, and core row counts, then drops scratch DB):
  ```sh
  PGHOST=postgres PGUSER=edufeedia_user PGPASSWORD=... sh scripts/restore_verify_postgres.sh /backups/<file>.dump
  ```
- Recommended cadence: daily automated backup + monthly restore drill.

## 2. Migrations, Deployment & Rollback
- `entrypoint.sh` fails fast on Alembic migration errors by default (`ALLOW_MIGRATION_FAILURE=false`) so the API never serves traffic on an outdated schema.
- Rollback flow:
  1. Restore previous immutable container tag (`previous_image_tag`).
  2. If a schema migration introduced a breaking change, run `python -m alembic downgrade <prev_rev>` or restore from the pre-deploy `pg_dump`.
  3. Verify `GET /live`, `GET /ready`, and `GET /metrics`.
- See `.github/workflows/deploy.yml` to bind your cloud provider's rollout CLI.

## 3. Horizontal Scaling & Brotli Compression
- Run multiple API replicas behind Nginx `least_conn` + `keepalive 32` with native Alpine Brotli (`Dockerfile.brotli`):
  ```sh
  docker compose -f docker-compose.yml -f docker-compose.scale.yml up -d --build --scale api=3
  ```
- Ensure `DB_POOL_SIZE * UVICORN_WORKERS * REPLICAS < postgres max_connections`.
- Bounded LRU caches (`EMBEDDING_CACHE_MAX_SIZE`, `RAG_EMBED_CACHE_MAX_SIZE`) keep per-worker memory flat.
- Scheduled background jobs (`run_jobs.py`) acquire Redis locks so replicas never double-execute.

## 4. Observability: p95 Latency, Prometheus & OpenTelemetry
- JSON metrics (with `p50`, `p95`, `p99`, cache hit ratio, circuit breakers): `GET /metrics` (guarded by `X-Metrics-Token` or admin JWT).
- Prometheus exposition format: `GET /metrics/prometheus` (same auth guard).
- SLO alerts template: `ops/prometheus/alerts.yml`.
- OpenTelemetry tracing: install `requirements-otel.txt` and set `OTEL_ENABLED=true`, `OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318/v1/traces`.

## 5. Password Hashing Upgrade (Argon2id)
- Default runtime uses salted `bcrypt` (work factor 12) and reads legacy PBKDF2 hashes.
- To enable Argon2id transparently: install `requirements-argon2.txt`. New hashes use Argon2id (`t=2, m=65536, p=2`) and existing bcrypt/PBKDF2 hashes automatically rehash to Argon2id on successful login.

## 6. Auth Token & Cookie Model
- Access JWT (15m TTL) is kept strictly in browser memory — never persisted in `localStorage`.
- Rotating refresh JWT (7d TTL) is set in an `HttpOnly`, `SameSite=Lax`, `Secure` (prod/staging) cookie scoped to `/api/v1/auth` with strict `Origin` CSRF validation (missing or disallowed `Origin` returns `403`).
- **Deployment requirement:** `SameSite=Lax` relies on the frontend SPA and `/api/v1/` sharing the **same site** (e.g. behind the single nginx origin in `docker-compose.yml`).
- Mobile/CLI API clients may continue passing `refresh_token` in JSON body and `Authorization: Bearer <access>`.
