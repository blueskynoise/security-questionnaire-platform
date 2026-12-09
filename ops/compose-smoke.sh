#!/usr/bin/env bash
# Compose smoke test: production and synthetic deployments, end to end, on a Docker host.
# Usage: ops/compose-smoke.sh            (from the repository root; needs docker compose v2, curl, python3)
# Everything runs under throwaway project names and volumes, removed on exit. Nothing else is touched.
#
# Covers: invalid-configuration refusals; production start-up; migrations at head; api and worker health;
# setup and authentication; persistence across restarts; synthetic (demo) start-up; environment isolation;
# backup and restore with the real ops scripts; restored sessions invalidated and sign-in suspended;
# break-glass recovery; questionnaire import/approve/export and blob restore (original and exports).
set -euo pipefail
trap 'printf "   FAIL: unexpected error at line %s (exit %s)\n" "$LINENO" "$?" >&2' ERR
cd "$(dirname "$0")/.."

P=sqp-smoke
D=sqp-smoke-demo
R=sqp-smoke-restore
PORT=18000
DEMO_PORT=18100
RESTORE_PORT=18200
WORK="$(mktemp -d)"
export POSTGRES_PASSWORD="smoke-$(openssl rand -hex 12)"
export SQP_SECRET_KEY="$(openssl rand -hex 32)"
export SQP_ENCRYPTION_KEY="$(openssl rand -hex 32)"
export SQP_COOKIE_SECURE=false
export DEMO_SECRET_KEY="$(openssl rand -hex 32)"
export DEMO_ENCRYPTION_KEY="$(openssl rand -hex 32)"
export SQP_SETUP_TOKEN="$(openssl rand -hex 16)"
export DEMO_SETUP_TOKEN="$SQP_SETUP_TOKEN"
export DEMO_PORT
ADMIN_EMAIL=smoke-admin@example.test
ADMIN_PASSWORD="smoke owner passphrase 1"

prod() { SQP_PORT=$PORT docker compose -p "$P" -f compose.yaml "$@"; }
demo() { docker compose -p "$D" -f compose.demo.yaml "$@"; }
rest() { SQP_PORT=$RESTORE_PORT docker compose -p "$R" -f compose.yaml "$@"; }
step() { printf '\n== %s\n' "$*"; }
ok() { printf '   ok: %s\n' "$*"; }
fail() { printf '   FAIL: %s\n' "$*" >&2; exit 1; }

cleanup() {
  status=$?
  if [ $status -ne 0 ]; then
    for p in "$P" "$D" "$R"; do docker compose -p "$p" -f compose.yaml logs --tail 80 2>/dev/null || true; done
  fi
  prod down -v --remove-orphans >/dev/null 2>&1 || true
  demo down -v --remove-orphans >/dev/null 2>&1 || true
  rest down -v --remove-orphans >/dev/null 2>&1 || true
  docker run --rm -v "$WORK:/w" alpine:3.20 rm -rf /w/backup >/dev/null 2>&1 || true
  rm -rf "$WORK"
  exit $status
}
trap cleanup EXIT

# curl with a cookie jar; mutating requests carry the SPA client header and echo the CSRF cookie.
call() {  # call <jar> <method> <url> [json]
  local jar=$1 method=$2 url=$3 body=${4:-}
  local csrf
  [ -f "$jar" ] || : > "$jar"  # awk on a missing jar would fail the pipeline under pipefail
  csrf="$(awk '$6=="sqp_csrf"{print $7}' "$jar" | tail -1)"
  curl -sS -o "$WORK/body" -w '%{http_code}' -b "$jar" -c "$jar" -X "$method" "$url" \
    -H 'content-type: application/json' -H 'x-sqp-client: web' ${csrf:+-H "x-csrf-token: $csrf"} \
    -H "x-sqp-setup-token: $SQP_SETUP_TOKEN" \
    ${body:+--data "$body"}
}
upload() {  # upload <jar> <url> <file>: the raw file is the request body
  local jar=$1 url=$2 file=$3 csrf
  csrf="$(awk '$6=="sqp_csrf"{print $7}' "$jar" | tail -1)"
  curl -sS -o "$WORK/body" -w '%{http_code}' -b "$jar" -c "$jar" -X POST "$url" \
    -H 'content-type: application/octet-stream' -H 'x-sqp-client: web' ${csrf:+-H "x-csrf-token: $csrf"} \
    --data-binary "@$file"
}
fetch() {  # fetch <jar> <url> <out>: download, print the status
  curl -sS -o "$3" -w '%{http_code}' -b "$1" "$2"
}
json() { python3 -c "import json,sys; d=json.load(open('$WORK/body')); print($1)"; }
wait_http() {  # wait_http <url> <seconds>
  for _ in $(seq 1 "$2"); do curl -fsS "$1" >/dev/null 2>&1 && return 0; sleep 1; done
  return 1
}
psql_in() { docker compose -p "$1" -f compose.yaml exec -T postgres psql -U sqp -d sqp -Atc "$2"; }

step "Invalid configuration is refused"
if (unset SQP_SECRET_KEY; prod config >/dev/null 2>&1); then fail "compose accepted a missing SQP_SECRET_KEY"; fi
ok "missing secret key: compose refuses to render the configuration"
prod build -q api
if docker run --rm -e SQP_ENVIRONMENT=production -e SQP_DATABASE_URL=postgresql+psycopg://x@nowhere/x \
     -e SQP_SECRET_KEY=short -e SQP_ENCRYPTION_KEY="$SQP_ENCRYPTION_KEY" sqp:local \
     python -c "from sqp.config import get_settings; get_settings()" >/dev/null 2>&1; then
  fail "a 5-character secret key was accepted"
fi
ok "short secret key: settings validation refuses"
if docker run --rm -e SQP_ENVIRONMENT=staging -e SQP_DATABASE_URL=postgresql+psycopg://x@nowhere/x \
     -e SQP_SECRET_KEY="$SQP_SECRET_KEY" -e SQP_ENCRYPTION_KEY="$SQP_ENCRYPTION_KEY" sqp:local \
     python -c "from sqp.config import get_settings; get_settings()" >/dev/null 2>&1; then
  fail "an unknown environment name was accepted"
fi
ok "unknown environment name: settings validation refuses"
if docker run --rm -e SQP_ENVIRONMENT=production -e SQP_DATABASE_URL=postgresql+psycopg://x@nowhere/x \
     -e SQP_SECRET_KEY="$SQP_SECRET_KEY" -e SQP_ENCRYPTION_KEY="$SQP_ENCRYPTION_KEY" \
     -e SQP_FORWARDED_ALLOW_IPS='*' sqp:local \
     python -c "from sqp.app import create_app; create_app(check_env=False)" >/dev/null 2>&1; then
  fail "SQP_FORWARDED_ALLOW_IPS='*' was accepted"
fi
ok "forwarded-allow-ips '*': application refuses to start"

step "Production start-up, migrations, health"
prod up -d --wait --wait-timeout 180
wait_http "http://127.0.0.1:$PORT/api/health" 60 || fail "api health"
ok "api healthy"
HEAD_REV="$(docker run --rm sqp:local sh -c 'cd /app && alembic heads 2>/dev/null' | awk '{print $1}')"
DB_REV="$(psql_in "$P" 'select version_num from alembic_version')"
[ -n "$HEAD_REV" ] && [ "$DB_REV" = "$HEAD_REV" ] || fail "migration revision $DB_REV, expected $HEAD_REV"
ok "migrations at head ($DB_REV)"
[ "$(psql_in "$P" 'select count(*) from workspace')" = "0" ] || fail "production did not start empty"
ok "production database starts empty"
for _ in $(seq 1 120); do
  N="$(psql_in "$P" "select count(*) from procrastinate_jobs where task_name like '%retry_stalled_jobs' and status = 'succeeded'")"
  [ "${N:-0}" -ge 1 ] && break
  sleep 1
done
[ "${N:-0}" -ge 1 ] || fail "worker never completed a periodic job"
ok "worker healthy: periodic job completed"

step "Setup and authentication"
JAR="$WORK/admin.jar"
CODE="$(call "$JAR" POST "http://127.0.0.1:$PORT/api/setup" \
  "{\"workspace_name\":\"Smoke\",\"admin_display_name\":\"Smoke Admin\",\"admin_email\":\"$ADMIN_EMAIL\",\"admin_password\":\"$ADMIN_PASSWORD\"}")"
[ "$CODE" = 201 ] || fail "setup returned $CODE"
ok "setup created the workspace and administrator"
CODE="$(call "$JAR" POST "http://127.0.0.1:$PORT/api/setup" '{"workspace_name":"x","admin_display_name":"x","admin_email":"x@example.test","admin_password":"another passphrase 1"}')"
[ "$CODE" = 409 ] || fail "second setup returned $CODE"
ok "setup refused once done"
[ "$(call "$JAR" GET "http://127.0.0.1:$PORT/api/people")" = 200 ] || fail "people with session"
[ "$(call "$WORK/anon.jar" GET "http://127.0.0.1:$PORT/api/people")" = 401 ] || fail "people without session"
[ "$(call "$WORK/anon.jar" POST "http://127.0.0.1:$PORT/api/auth/login" "{\"email\":\"$ADMIN_EMAIL\",\"password\":\"wrong password value\"}")" = 401 ] \
  || fail "wrong password accepted"
ok "session required; wrong password refused"
CODE="$(call "$JAR" POST "http://127.0.0.1:$PORT/api/people" '{"display_name":"Viewer","email":"viewer@example.test","roles":["viewer"],"login_enabled":true,"initial_password":"temporary smoke words 1"}')"
[ "$CODE" = 201 ] || fail "create viewer returned $CODE"
ok "viewer created"

step "Questionnaire: import, answer, approve, export (M2)"
CSV=backend/tests/fixtures/csv/templates/quillon-security-survey.csv
CODE="$(upload "$JAR" "http://127.0.0.1:$PORT/api/imports?filename=quillon-security-survey.csv" "$CSV")"
[ "$CODE" = 201 ] || fail "upload returned $CODE: $(cat "$WORK/body")"
DOC_ID="$(json "d['document']['id']")"
MAPPING="$(json "json.dumps(d['proposal']['mapping'])")"
CODE="$(call "$JAR" POST "http://127.0.0.1:$PORT/api/imports/$DOC_ID/confirm" "{\"mapping\":$MAPPING}")"
[ "$CODE" = 201 ] || fail "confirm returned $CODE: $(cat "$WORK/body")"
QN_ID="$(json "d['questionnaire_id']")"
call "$JAR" GET "http://127.0.0.1:$PORT/api/questionnaires/$QN_ID/questions" >/dev/null
Q_ID="$(json "d[0]['id']")"
CODE="$(call "$JAR" PUT "http://127.0.0.1:$PORT/api/questions/$Q_ID/answer" '{"base_version_id":null,"choice":null,"text":"Smoke-test answer, approved."}')"
[ "$CODE" = 200 ] || fail "save answer returned $CODE"
V_ID="$(json "d['question']['current']['id']")"
[ "$(call "$JAR" POST "http://127.0.0.1:$PORT/api/questions/$Q_ID/approve" "{\"version_id\":\"$V_ID\"}")" = 200 ] || fail "approve"
CODE="$(call "$JAR" POST "http://127.0.0.1:$PORT/api/questionnaires/$QN_ID/exports" '{"kind":"working"}')"
[ "$CODE" = 201 ] || fail "export returned $CODE: $(cat "$WORK/body")"
EXPORT_ID="$(json "d['export']['id']")"
EXPORT_SHA="$(json "d['export']['sha256']")"
[ "$(fetch "$JAR" "http://127.0.0.1:$PORT/api/exports/$EXPORT_ID/download" "$WORK/export.csv")" = 200 ] || fail "download export"
grep -q "Smoke-test answer, approved." "$WORK/export.csv" || fail "approved answer missing from the export"
ok "import, approve and export work in the deployed image (export sha256 ${EXPORT_SHA:0:12}…)"
cp "$JAR" "$WORK/admin-before-backup.jar"

step "Persistence across restarts"
prod restart api worker >/dev/null
prod up -d --wait --wait-timeout 120
wait_http "http://127.0.0.1:$PORT/api/health" 60 || fail "api health after restart"
[ "$(call "$JAR" GET "http://127.0.0.1:$PORT/api/people")" = 200 ] || fail "session lost on restart"
[ "$(json 'len(d)')" = 2 ] || fail "people lost on restart"
prod down >/dev/null
prod up -d --wait --wait-timeout 180
wait_http "http://127.0.0.1:$PORT/api/health" 60 || fail "api health after down/up"
[ "$(call "$JAR" GET "http://127.0.0.1:$PORT/api/people")" = 200 ] || fail "session lost on down/up"
ok "data and sessions survive container restart and re-creation (named volumes)"

step "Synthetic (demo) deployment"
demo up -d --wait --wait-timeout 180
wait_http "http://127.0.0.1:$DEMO_PORT/api/health" 60 || fail "demo api health"
call "$WORK/demo.jar" GET "http://127.0.0.1:$DEMO_PORT/api/auth/session" >/dev/null
[ "$(json "d['environment']")" = demo ] || fail "demo reports another environment"
CODE="$(call "$WORK/demo.jar" POST "http://127.0.0.1:$DEMO_PORT/api/setup" '{"workspace_name":"Demo","admin_display_name":"Demo Admin","admin_email":"demo@example.test","admin_password":"synthetic workspace key 7"}')"
[ "$CODE" = 201 ] || fail "demo setup returned $CODE: $(cat "$WORK/body")"
demo exec -T api python -m sqp demo-seed >/dev/null || fail "demo-seed failed in the demo deployment"
ok "demo deployment starts, reports demo, seeds synthetic data"

step "Environment isolation"
if prod exec -T api python -m sqp demo-seed >/dev/null 2>&1; then fail "demo-seed ran against production"; fi
ok "demo-seed refused in production (INV-11)"
[ "$(psql_in "$P" "select count(*) from scope_entities")" = "0" ] || fail "synthetic data reached production"
ok "production has no synthetic scopes"
if prod run --rm --no-deps -e SQP_ENVIRONMENT=demo worker python -m sqp check-env >/dev/null 2>&1; then
  fail "a demo-configured process accepted the production database"
fi
ok "demo configuration refuses the production database"
docker volume inspect "${P}_pgdata" "${D}_demo_pgdata" >/dev/null || fail "expected separate volumes"
ok "separate projects, networks and volumes (${P}_pgdata vs ${D}_demo_pgdata)"

step "Backup (ops/backup.sh inside a throwaway client container)"
mkdir -p "$WORK/backup"
docker run --rm --network "${P}_default" -v "$PWD/ops:/ops:ro" -v "${P}_blobs:/blobs:ro" -v "$WORK/backup:/backup" \
  -e PG_DSN="postgresql://sqp:$POSTGRES_PASSWORD@postgres:5432/sqp" -e SQP_BLOB_PATH=/blobs \
  postgres:16-bookworm /ops/backup.sh /backup > "$WORK/backup.out"
BACKUP="$(tail -1 "$WORK/backup.out")"
ok "backup written ($(basename "$BACKUP"))"
# After the backup: the viewer is deactivated.
VIEWER_ID="$(call "$JAR" GET "http://127.0.0.1:$PORT/api/people" >/dev/null; json "[p['id'] for p in d if p['email']=='viewer@example.test'][0]")"
[ "$(call "$JAR" PATCH "http://127.0.0.1:$PORT/api/people/$VIEWER_ID" '{"status":"deactivated"}')" = 200 ] || fail "deactivate"
ok "viewer deactivated after the backup"

step "Restore into a fresh deployment (ops/restore.sh)"
rest up -d --wait --wait-timeout 120 postgres
docker run --rm --network "${R}_default" -v "$PWD/ops:/ops:ro" -v "${R}_blobs:/blobs" -v "$WORK/backup:/backup:ro" \
  -e PG_DSN="postgresql://sqp:$POSTGRES_PASSWORD@postgres:5432/sqp" -e SQP_BLOB_PATH=/blobs \
  postgres:16-bookworm /ops/restore.sh "$BACKUP" \
  > "$WORK/restore.out" || { cat "$WORK/restore.out"; fail "restore script"; }
grep -q "suspended sign-in" "$WORK/restore.out" || fail "restore did not suspend sign-in"
ok "$(grep 'revoked' "$WORK/restore.out"); $(grep 'suspended' "$WORK/restore.out" | cut -d';' -f1)"
rest up -d --wait --wait-timeout 180
wait_http "http://127.0.0.1:$RESTORE_PORT/api/health" 60 || fail "restored api health"
cp "$WORK/admin-before-backup.jar" "$WORK/replay.jar"  # cookies are per host, not per port
[ "$(call "$WORK/replay.jar" GET "http://127.0.0.1:$RESTORE_PORT/api/people")" = 401 ] || fail "restored session still valid"
ok "a session cookie from before the backup is rejected by the restored deployment"
[ "$(call "$WORK/r1.jar" POST "http://127.0.0.1:$RESTORE_PORT/api/auth/login" "{\"email\":\"$ADMIN_EMAIL\",\"password\":\"$ADMIN_PASSWORD\"}")" = 401 ] \
  || fail "sign-in not suspended after restore"
ok "sign-in suspended until access is reviewed"
TEMP="$(rest exec -T api python -m sqp reset-admin --email "$ADMIN_EMAIL" | awk '{print $NF}')"
[ "$(call "$WORK/r2.jar" POST "http://127.0.0.1:$RESTORE_PORT/api/auth/login" "{\"email\":\"$ADMIN_EMAIL\",\"password\":\"$TEMP\"}")" = 200 ] \
  || fail "reset-admin temporary password refused"
[ "$(call "$WORK/r2.jar" GET "http://127.0.0.1:$RESTORE_PORT/api/people")" = 403 ] || fail "temporary password not forced to change"
[ "$(call "$WORK/r2.jar" POST "http://127.0.0.1:$RESTORE_PORT/api/auth/password" "{\"current_password\":\"$TEMP\",\"new_password\":\"restored owner passphrase 2\"}")" = 204 ] \
  || fail "password change after reset-admin"
[ "$(call "$WORK/r2.jar" GET "http://127.0.0.1:$RESTORE_PORT/api/people")" = 200 ] || fail "people after recovery"
[ "$(json 'len(d)')" = 2 ] || fail "restored people count"
ok "break-glass recovery works; restored data intact (2 people)"
[ "$(fetch "$WORK/r2.jar" "http://127.0.0.1:$RESTORE_PORT/api/questionnaires/$QN_ID/original" "$WORK/original.csv")" = 200 ] \
  || fail "original upload missing after restore"
cmp -s "$WORK/original.csv" "$CSV" || fail "restored original differs from the uploaded file"
[ "$(fetch "$WORK/r2.jar" "http://127.0.0.1:$RESTORE_PORT/api/exports/$EXPORT_ID/download" "$WORK/export-restored.csv")" = 200 ] \
  || fail "export missing after restore"
cmp -s "$WORK/export-restored.csv" "$WORK/export.csv" || fail "restored export differs"
CODE="$(call "$WORK/r2.jar" POST "http://127.0.0.1:$RESTORE_PORT/api/questionnaires/$QN_ID/export-plan" '{"kind":"working"}')"
[ "$CODE" = 200 ] && [ "$(json "d['can_export']")" = True ] || fail "export plan after restore returned $CODE: $(cat "$WORK/body")"
ok "blobs restored: original byte-identical, earlier export intact, new export passes the hash check (V4)"
[ "$(psql_in "$R" "select count(*) from events where type = 'person.login_suspended_by_restore'")" = 2 ] || fail "suspension events"
ok "suspension recorded as audit events"

printf '\nCompose smoke test passed.\n'
