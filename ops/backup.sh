#!/usr/bin/env bash
# Back up the database and the blob volume into one directory with a checksum manifest.
# Usage: ops/backup.sh <output-dir>
# Env:   PG_DSN (libpq URL without a password, e.g. postgresql://user@host:5432/sqp; supply the password via
#        PGPASSFILE or ~/.pgpass so it does not appear in the process list), SQP_BLOB_PATH (blob directory;
#        leave unset with SQP_BLOB_BACKEND=postgres, where original files are inside the database dump)
set -euo pipefail
umask 077  # before anything is created: the backup directory and files are owner-only (review F15)
OUT="${1:?usage: backup.sh <output-dir>}"
: "${PG_DSN:?set PG_DSN}"
if [ "${SQP_BLOB_BACKEND:-filesystem}" != "postgres" ]; then : "${SQP_BLOB_PATH:?set SQP_BLOB_PATH}"; fi
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="$OUT/sqp-backup-$STAMP"
mkdir -p "$DEST"

# Custom-format dump: consistent snapshot, restorable with pg_restore, includes the job queue tables.
pg_dump --format=custom --no-owner --no-privileges --file="$DEST/db.dump" "$PG_DSN"
if [ -n "${SQP_BLOB_PATH:-}" ] && [ -d "$SQP_BLOB_PATH" ]; then
  tar -C "$SQP_BLOB_PATH" -czf "$DEST/blobs.tar.gz" .
else
  tar -czf "$DEST/blobs.tar.gz" --files-from /dev/null  # postgres blob backend: files are in db.dump
fi

REVISION="$(psql "$PG_DSN" -Atc 'select version_num from alembic_version' 2>/dev/null || echo unknown)"
ENVIRONMENT="$(psql "$PG_DSN" -Atc 'select environment from workspace where id = 1' 2>/dev/null || true)"
(
  cd "$DEST"
  sha256sum db.dump blobs.tar.gz > SHA256SUMS
  cat > manifest.json <<JSON
{"created_at": "$STAMP", "alembic_revision": "$REVISION", "workspace_environment": "${ENVIRONMENT:-none}",
 "files": ["db.dump", "blobs.tar.gz"], "checksums": "SHA256SUMS"}
JSON
)
echo "$DEST"
