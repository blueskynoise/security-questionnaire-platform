# Backup and restore

Status: **Implemented; procedure exercised once in M1** (see "Exercise record" below). The deletion-log replay is **Planned** for M9 (09 M9, gate P5).

A backup consists of two parts, which must be taken and restored together:

| Part | What it holds | How |
|---|---|---|
| Database | Every record: workspace, people, sessions, events, job queue, and later questionnaires, knowledge and tombstones | `pg_dump --format=custom` (a consistent snapshot) |
| Blob volume (`/data/blobs`) | Original uploaded files, immutable and content-addressed (11 §3) | `tar` of the volume |

`ops/backup.sh` and `ops/restore.sh` implement both steps with a checksum manifest. They need `pg_dump`, `pg_restore`, `psql`, `tar` and `sha256sum` (PostgreSQL 16 client tools).

## Backing up

Backups contain everything the workspace holds, including customer questionnaire content once real data is allowed. Store them encrypted, with access limited like the production database (gate P5; O2 decides where).

**Local tools:**

```bash
PG_DSN=postgresql://sqp:...@host:5432/sqp SQP_BLOB_PATH=/path/to/blobs ops/backup.sh /secure/backups
```

**Docker Compose deployment** (the application images don't ship PostgreSQL client tools; use the postgres container and a throwaway container for the volume):

```bash
STAMP=$(date -u +%Y%m%dT%H%M%SZ); mkdir -p backups/$STAMP
docker compose exec -T postgres pg_dump -U sqp --format=custom --no-owner --no-privileges sqp > backups/$STAMP/db.dump
docker run --rm -v sqp_blobs:/data/blobs:ro -v "$PWD/backups/$STAMP":/out alpine tar -C /data/blobs -czf /out/blobs.tar.gz .
(cd backups/$STAMP && sha256sum db.dump blobs.tar.gz > SHA256SUMS)
```

The dump is consistent on its own. Blobs are write-once, so a blob written during the backup is at worst present without a database row referencing it. That is harmless, and the reverse cannot happen if the database dump is taken **before** the blob archive, as above.

**Rotation.** Deleted content survives in backups until they rotate out (10 §3.3). The rotation window is an organizational decision (O2). Choose one no longer than the shortest retention period you rely on, or accept and document the difference.

## Restoring

1. **Stop the application** (api and worker).
2. Create an **empty** database and an **empty** blob directory or volume. The restore script refuses to write into a non-empty target, and refuses if a checksum doesn't match.
3. Restore:

   ```bash
   PG_DSN=postgresql://sqp:...@host:5432/sqp_restored SQP_BLOB_PATH=/path/to/empty/blobs ops/restore.sh /secure/backups/sqp-backup-<stamp>
   ```

   For Compose, use `docker compose exec -T postgres pg_restore -U sqp -d sqp --no-owner --exit-on-error < db.dump` into a fresh volume. Unpack `blobs.tar.gz` into the empty blob volume with a throwaway container. Then run the session revocation and sign-in suspension SQL shown in `ops/restore.sh`.
4. The script **revokes every restored session and suspends sign-in for everyone** (one `person.login_suspended_by_restore` audit event per person). Revoking sessions alone is *not* enough: a backup cannot know about deactivations, disabled sign-ins or password changes made after it, so those would be silently undone (independent review F3; an earlier version of this document wrongly claimed session revocation prevented that).
5. **Recover access deliberately:**
   - `python -m sqp reset-admin --email <admin email>` (in Compose: `docker compose exec api python -m sqp reset-admin --email …`) prints a one-time temporary password for that administrator and re-enables their sign-in. If no administrator can sign in at all, add `--grant-admin` to make the named person an administrator (refused while any active administrator exists).
   - That administrator reviews **Settings → People** and re-enables sign-in only for people whose access is still current, and resets the password of anyone whose password changed after the backup date (the manifest's `created_at`).
   - Changes made after the backup are also missing from the restored audit log; reconstruct them from the organization's own records.
6. **Deletion-log replay (M9).** Deletions executed after the backup must be re-applied before reopening (03 §5). The `deletion_log` table and retention jobs don't exist yet. Until they do, the script **fails closed** if it finds a `deletion_log` table, so no future restore can silently resurrect deleted content with this version of the script. M9 adds the replay, plus an export of the live deletion log taken before the restore.
7. Run `python -m sqp check-env` with the deployment's configuration. It refuses if the restored workspace belongs to the other environment (INV-11). Then start the application.
8. **Job queue.** Jobs that were running at backup time are restored as `doing`, with stale worker heartbeats. The periodic `retry_stalled_jobs` task reschedules them within about a minute (ADR 0001). Task bodies are idempotent.

## Exercise record

| Run | Date | Environment | Result |
|---|---|---|---|
| M1 | 2026-12-05 | Local PostgreSQL 16.15 with `ops/backup.sh` and `ops/restore.sh`. The source was the e2e database after the full Playwright journey (workspace, 3 people, 2 credentials, 2 sessions, 2 scopes, 17 events, 4 idempotency records), plus a blob directory with 2 files | **Passed:** row counts identical for every table; MD5 over people, events, scopes and credentials identical; blob SHA-256 listing identical; environment-immutability and append-only triggers active after restore; `check-env` passes with production configuration and refuses with demo configuration; the app started on the restored database, the administrator signed in, and the people API returned 3 rows; restored sessions revoked (1 active session revoked). *Superseded by the review fix:* restore now also suspends sign-in; re-exercised by the automated test `backend/tests/test_backup_restore.py`, which runs both scripts on every CI run. **Refusals verified:** non-empty target database (exit 2), non-empty blob directory (exit 2), tampered dump (checksum mismatch, exit 2, nothing written) |
| M9 | — | Compose deployment, including the deletion-log replay | Planned |

**Not exercised in M1:** the Docker Compose variants of the commands above. The development container has no Docker daemon. The `image` CI job builds the image, but Compose-level backup and restore remains to be run on a Docker host. That run is recorded as a known limitation in `docs/evidence/M1.md`.
