#!/bin/sh
# Verified PostgreSQL Restore Drill Script
# Validates SHA-256 checksum, restores into an isolated scratch DB, checks tables & Alembic revision, then drops scratch DB.
set -eu

DUMP_FILE="${1:?Usage: restore_verify_postgres.sh <path-to-dump-file>}"
SUM_FILE="${DUMP_FILE}.sha256"
: "${PGHOST:?PGHOST must be set}"
: "${PGUSER:?PGUSER must be set}"
: "${PGPASSWORD:?PGPASSWORD must be set}"
PGPORT="${PGPORT:-5432}"
VERIFY_DB="edufeedia_restore_verify_$(date -u +%s)"

if [ ! -f "${DUMP_FILE}" ]; then
  echo "[restore-verify] Dump file not found: ${DUMP_FILE}" >&2
  exit 1
fi

if [ -f "${SUM_FILE}" ]; then
  echo "[restore-verify] Verifying SHA-256 checksum..."
  sha256sum -c "${SUM_FILE}"
else
  echo "[restore-verify] WARNING: Checksum file missing (${SUM_FILE})." >&2
fi

cleanup() {
  echo "[restore-verify] Dropping scratch database ${VERIFY_DB}..."
  dropdb -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" --if-exists "${VERIFY_DB}" || true
}
trap cleanup EXIT

echo "[restore-verify] Creating scratch database ${VERIFY_DB}..."
createdb -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" "${VERIFY_DB}"

echo "[restore-verify] Restoring ${DUMP_FILE}..."
pg_restore --no-owner --no-acl --exit-on-error -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" -d "${VERIFY_DB}" "${DUMP_FILE}"

echo "[restore-verify] Verifying core tables and Alembic revision..."
psql -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" -d "${VERIFY_DB}" -v ON_ERROR_STOP=1 -c "
  SELECT version_num FROM alembic_version;
  SELECT count(*) AS user_count FROM users;
  SELECT count(*) AS content_count FROM content_items;
"

echo "[restore-verify] Restore verification PASSED."
