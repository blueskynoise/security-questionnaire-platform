# Compose smoke test

A reproducible check that the Docker Compose deployment works end to end. It is automated in
`ops/compose-smoke.sh` and runs in CI (job `compose`) on GitHub's Docker-enabled runners.

## Running it

On any host with Docker Engine, Docker Compose v2, `curl`, `openssl` and `python3`, from the repository root:

```bash
ops/compose-smoke.sh
```

It uses throwaway project names (`sqp-smoke`, `sqp-smoke-demo`, `sqp-smoke-restore`), host ports
18000, 18100 and 18200 on 127.0.0.1, freshly generated secrets, and removes every container, network and volume
it created on exit (including on failure, after printing recent logs). It never touches the `sqp` or `sqp-demo`
projects.

## What it checks

| # | Area | Check |
|---|---|---|
| 1 | Invalid configuration | Missing `SQP_SECRET_KEY` → Compose refuses to render; a short secret key, an unknown environment name, and `SQP_FORWARDED_ALLOW_IPS='*'` → the application refuses to start |
| 2 | Production start-up | `docker compose up --wait` brings api, worker and postgres up; `/api/health` answers |
| 3 | Migrations | The database's Alembic revision equals the image's head revision; the workspace table is empty (production starts empty) |
| 4 | Worker health | A periodic job (`retry_stalled_jobs`) completes, which proves the worker is connected and processing |
| 5 | Setup and authentication | Setup creates the workspace once and refuses a second time; authenticated requests succeed; anonymous requests get 401; a wrong password gets 401; a viewer can be created |
| 5a | Questionnaire workflow (M2) | A fictional CSV is uploaded, its proposed structure confirmed, one answer saved and approved, and a working export generated and downloaded from the deployed image; the approved text is in the file |
| 6 | Persistence | After `restart` and after `down`/`up` (named volumes kept), the session and the data are still there |
| 7 | Synthetic start-up | The demo deployment starts, reports `environment: demo`, accepts setup and runs `demo-seed` |
| 8 | Environment isolation | `demo-seed` is refused in production (INV-11); production has no synthetic scopes; a demo-configured process refuses the production database; separate projects and volumes |
| 9 | Backup | `ops/backup.sh` runs in a throwaway PostgreSQL client container on the deployment network, covering the database and the blob volume |
| 10 | Restore | After the backup the viewer is deactivated. `ops/restore.sh` restores into a fresh project: restored sessions are revoked, sign-in is suspended for everyone (review F3), a session cookie from before the backup is rejected, and `python -m sqp reset-admin` recovers the administrator, who must change the temporary password; restored data is intact and the suspensions are audit events. Blobs: the original upload downloads byte-identical to the fixture, the earlier export downloads byte-identical, and a new export plan passes the original's hash check (V4) |

## Verification record

| Date | Where | Result |
|---|---|---|
| — | Local development container | **Not run: no Docker daemon is available in the development environment.** This is a verification limitation, not a pass |
| 2026-12-05 | GitHub Actions, job `compose`, commit dfebd28 ([run 47561326010](https://github.com/blueskynoise/security-questionnaire-platform/actions/runs/47561326010/job/145803117925)) | **Passed**, checks 1–10. Earlier runs failed in the script itself (cookie jar created too late; demo password contained the e-mail's local part) and were fixed in c179457 and dfebd28 |
| 2026-12-05 | GitHub Actions, job `compose`, commit 89e03b8 ([run 47563562448](https://github.com/blueskynoise/security-questionnaire-platform/actions/runs/47563562448/job/145810126309)) | **Passed**, checks 1–10 including 5a (questionnaire import, approval and export in the deployed image) and the blob restore checks (original and export byte-identical after restore; V4 passes) |
| 2026-12-05 | GitHub Actions, job `compose`, commit c3c0497 ([run 47567520984](https://github.com/blueskynoise/security-questionnaire-platform/actions/runs/47567520984)) | **Passed**, checks 1–10, after the M2 review fixes |
