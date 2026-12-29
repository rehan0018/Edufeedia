#!/bin/sh
# Automated PostgreSQL Backup Script (custom format + SHA-256 checksum + retention pruning)
# Optional offsite upload: set BACKUP_S3_URI (e.g. s3://my-bucket/edufeedia-backups) and configure AWS CLI credentials.
set -eu

: "${PGHOST:?PGHOST must be set}"
: "${PGUSER:?PGUSER must be set}"
: "${PGPASSWORD:?PGPASSWORD must be set}"
: "${PGDATABASE:?PGDATABASE must be set}"

PGPORT="${PGPORT:-5432}"
BACKUP_DIR="${BACKUP_DIR:-/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/${PGDATABASE}_${TIMESTAMP}.dump"
SUM_FILE="${OUT_FILE}.sha256"

mkdir -p "${BACKUP_DIR}"
echo "[backup] Starting pg_dump for ${PGDATABASE} -> ${OUT_FILE}"
pg_dump --format=custom --no-owner --no-acl -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" -d "${PGDATABASE}" -f "${OUT_FILE}"

sha256sum "${OUT_FILE}" > "${SUM_FILE}"
echo "[backup] Checksum written to ${SUM_FILE}"

if [ -n "${BACKUP_S3_URI:-}" ]; then
  if command -v aws >/dev/null 2>&1; then
    echo "[backup] Uploading backup and checksum to ${BACKUP_S3_URI}"
    aws s3 cp "${OUT_FILE}" "${BACKUP_S3_URI%/}/$(basename "${OUT_FILE}")"
    aws s3 cp "${SUM_FILE}" "${BACKUP_S3_URI%/}/$(basename "${SUM_FILE}")"
  else
    echo "[backup] ERROR: BACKUP_S3_URI is set but aws CLI is not installed." >&2
    exit 1
  fi
fi

# Prune backups older than RETENTION_DAYS
find "${BACKUP_DIR}" -type f \( -name "*.dump" -o -name "*.dump.sha256" \) -mtime +"${RETENTION_DAYS}" -delete
echo "[backup] Completed successfully (retention=${RETENTION_DAYS}d)."
