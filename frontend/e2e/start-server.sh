#!/usr/bin/env bash
# Starts the real backend serving the built SPA against a fresh, empty e2e database.
set -euo pipefail
ADMIN_DSN="${SQP_TEST_ADMIN_DSN:-postgresql://postgres@localhost:5432/postgres}"
DB="${SQP_E2E_DB:-sqp_e2e}"
BASE="${ADMIN_DSN%/*}"
psql "$ADMIN_DSN" -qc "drop database if exists \"$DB\" with (force)" -c "create database \"$DB\""
export SQP_ENVIRONMENT="${SQP_E2E_ENVIRONMENT:-production}"
export SQP_DATABASE_URL="${BASE/postgresql:/postgresql+psycopg:}/$DB"
export SQP_SECRET_KEY="e2e-secret-key-not-for-production-000000"
export SQP_ENCRYPTION_KEY="e2e-encryption-key-not-for-production-00"
export SQP_COOKIE_SECURE=false
# First-run setup always needs a token (the specs type this one).
export SQP_SETUP_TOKEN="e2e-setup-token-not-a-secret-0123"
# The rule-based test provider (no network, no cost) lets the M5 journey draft without any paid inference.
export SQP_AI_DETERMINISTIC_PROVIDER=true
export SQP_BLOB_PATH="${SQP_E2E_BLOBS:-${TMPDIR:-/tmp}/sqp-e2e-blobs-$DB}"
rm -rf "$SQP_BLOB_PATH" && mkdir -p "$SQP_BLOB_PATH"
export SQP_FRONTEND_DIST="$(cd "$(dirname "$0")/.." && pwd)/dist"
cd "$(dirname "$0")/../../backend"
uv run python -m sqp migrate
# The worker processes historical imports and normalization runs (M3); stopped with the server.
uv run python -m sqp worker &
WORKER=$!
trap 'kill "$WORKER" 2>/dev/null || true' EXIT INT TERM
uv run uvicorn --factory sqp.app:create_app --host 127.0.0.1 --port "${SQP_E2E_PORT:-8123}"
