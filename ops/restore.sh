#!/usr/bin/env bash
# Restore a backup made by ops/backup.sh into an EMPTY database and an EMPTY blob directory.
# Usage: ops/restore.sh <backup-dir>
# Env:   PG_DSN (target database, must exist and be empty), SQP_BLOB_PATH (target directory, empty)
# The application must be stopped. Run `python -m sqp check-env` with the deployment's configuration
# before starting it again (the restore refuses to continue if the workspace environment differs).
set -euo pipefail
SRC="${1:?usage: restore.sh <backup-dir>}"
: "${PG_DSN:?set PG_DSN}" "${SQP_BLOB_PATH:?set SQP_BLOB_PATH}"

(cd "$SRC" && sha256sum --check --quiet SHA256SUMS) || { echo "checksum mismatch: refusing to restore" >&2; exit 2; }

TABLES="$(psql "$PG_DSN" -Atc "select count(*) from information_schema.tables where table_schema = 'public'")"
if [ "$TABLES" != "0" ]; then
  echo "target database is not empty ($TABLES tables): restore into a fresh database" >&2
  exit 2
fi
mkdir -p "$SQP_BLOB_PATH"
if [ -n "$(ls -A "$SQP_BLOB_PATH")" ]; then
  echo "target blob directory is not empty: refusing to overwrite" >&2
  exit 2
fi

pg_restore --no-owner --no-privileges --exit-on-error --dbname="$PG_DSN" "$SRC/db.dump"
tar -C "$SQP_BLOB_PATH" -xzf "$SRC/blobs.tar.gz"

# Deletion-log replay (03 §5, 10 §3.3): deletions executed after this backup was taken must be re-applied
# before reopening. The deletion_log table and retention jobs arrive with M9; until then this step
# fails closed if the table exists, so a restore can never silently resurrect deleted content.
HAS_LOG="$(psql "$PG_DSN" -Atc "select to_regclass('public.deletion_log') is not null")"
if [ "$HAS_LOG" = "t" ]; then
  echo "deletion_log present but replay is not implemented in this version: do not reopen; see docs/operations/backup-restore.md" >&2
  exit 3
fi

# Sign-outs, deactivations and password changes made after the backup would otherwise be undone:
# revoke every restored session so everyone signs in again.
REVOKED="$(psql "$PG_DSN" -Atc "with r as (update sessions set revoked_at = now() where revoked_at is null returning 1) select count(*) from r")"
echo "revoked $REVOKED restored session(s)"

echo "restored: revision $(psql "$PG_DSN" -Atc 'select version_num from alembic_version')," \
  "environment $(psql "$PG_DSN" -Atc 'select environment from workspace where id = 1')"
