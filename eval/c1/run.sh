#!/usr/bin/env bash
# One evaluation pass on its own throwaway database, server and workers (synthetic data only).
#
#   eval/c1/run.sh <name> <port> [run.py options]
#
# Out of band (no usable API key here): C1_OOB_DIR=<dir> eval/c1/run.sh <name> <port> --phase capture,
# answer the requests (oob.py), then C1_TEMPLATE=<name> eval/c1/run.sh <name2> <port> --phase replay
# --state <capture out>/state.json, which drafts again on a copy of the captured workspace.
#
# Needs a local PostgreSQL (SQP_TEST_ADMIN_DSN, default postgres:postgres@localhost) and, for a real
# model, the key in the variable C1_KEY_ENV names (default ANTHROPIC_API_KEY). The key is handed to the
# server as SQP_AI_KEY_EVAL and is never written anywhere. SQP_AI_SPEND_CEILING_USD caps the pass
# whatever --limit-usd says (default 5).
set -euo pipefail
NAME=$1 PORT=$2; shift 2
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT=${C1_OUT:-$ROOT/eval/c1/runs}/$NAME
ADMIN=${SQP_TEST_ADMIN_DSN:-postgresql://postgres:postgres@localhost:5432/postgres}
DB=sqp_c1_$(echo "$NAME" | tr -c 'a-z0-9\n' '_')
mkdir -p "$OUT"
# A replay starts from a copy of the captured workspace (C1_TEMPLATE=<capture name>), so ids match.
TEMPLATE=""; if [ -n "${C1_TEMPLATE:-}" ]; then TEMPLATE="template \"sqp_c1_$(echo "$C1_TEMPLATE" | tr -c 'a-z0-9\n' '_')\""; fi
psql "$ADMIN" -qc "drop database if exists \"$DB\" with (force)" -c "create database \"$DB\" $TEMPLATE"
export SQP_ENVIRONMENT=demo SQP_COOKIE_SECURE=false
export SQP_DATABASE_URL=${ADMIN%/*}/$DB; SQP_DATABASE_URL=${SQP_DATABASE_URL/postgresql:/postgresql+psycopg:}
export SQP_SECRET_KEY=c1-eval-secret-key-not-for-production-000000 SQP_ENCRYPTION_KEY=c1-eval-encryption-key-not-for-production-0
export SQP_SETUP_TOKEN=c1-eval-setup-token-not-a-secret-0123 SQP_BLOB_BACKEND=postgres
export SQP_AI_SPEND_CEILING_USD=${SQP_AI_SPEND_CEILING_USD:-5}
KEYVAR=${C1_KEY_ENV:-ANTHROPIC_API_KEY}
if [ -n "${!KEYVAR:-}" ]; then export SQP_AI_KEY_EVAL=${!KEYVAR}; fi
case " $* " in *" --provider deterministic "*|*" --provider=deterministic "*) export SQP_AI_DETERMINISTIC_PROVIDER=true;; esac
case " $* " in *"--provider"*) ;; *) export SQP_AI_DETERMINISTIC_PROVIDER=true;; esac
cd "$ROOT/backend"
uv run python -m sqp migrate >"$OUT/server.log" 2>&1
PIDS=()
# With C1_OOB_DIR set, the worker records requests and replays out-of-band answers (worker.py).
WORKER=(-m sqp worker); if [ -n "${C1_OOB_DIR:-}" ]; then WORKER=("$ROOT/eval/c1/worker.py"); export C1_OOB_DIR; fi
for _ in 1 2 3; do uv run python "${WORKER[@]}" >>"$OUT/worker.log" 2>&1 & PIDS+=($!); done
uv run uvicorn --factory sqp.app:create_app --host 127.0.0.1 --port "$PORT" >>"$OUT/server.log" 2>&1 & PIDS+=($!)
trap 'kill "${PIDS[@]}" 2>/dev/null || true' EXIT INT TERM
for _ in $(seq 60); do curl -fs "http://127.0.0.1:$PORT/api/health" >/dev/null && break; sleep 1; done
uv run python "$ROOT/eval/c1/run.py" --base "http://127.0.0.1:$PORT" --out "$OUT" "$@"
