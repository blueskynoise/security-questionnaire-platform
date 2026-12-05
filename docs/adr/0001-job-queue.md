# ADR 0001 — Background job queue

- **Status:** Accepted (M1 spike, 2026-12-05)
- **Decision owner:** product owner (D9). Evaluation by the implementing agent.
- **Evidence:** `backend/spikes/job_queue/` (8 spike tests against PostgreSQL 16 and real worker processes). All pass: `uv run pytest spikes/job_queue`.

## Context

D9 asks for a maintained, appropriately scoped PostgreSQL-backed job library, if one meets the requirements without new infrastructure. It rules out custom queue infrastructure built just to reduce dependency count. Jobs in this product include: import parsing, normalization runs, AI draft generation, metric snapshots, recommendation rules, freshness sweeps and retention runs.

## Decision

Use **procrastinate 3.x** (`procrastinate>=3.12,<4`), pinned within the major version, with its schema managed through our Alembic migrations.

## Evaluation against the D9 criteria

| Criterion | Result | Evidence |
|---|---|---|
| Durable execution | Jobs are rows in `procrastinate_jobs`. **Transactional enqueue** is supported: `task.configure(connection=…)` inserts the job on our own connection, so the job exists only if the state change commits | `test_transactional_enqueue_commit_and_rollback` |
| Retries and backoff | `RetryStrategy` with constant, linear or exponential waits and per-exception filters. Failures end visibly as `failed`. **Note:** `max_attempts=N` means N *retries*, so N+1 attempts in total | `test_retries_backoff_and_failure_visibility`, `test_status_visibility` |
| Idempotency | `queueing_lock` rejects a duplicate while an equivalent job is queued (`AlreadyEnqueued`). Our keys follow the 02 §9 convention, for example `generate_draft:{question}:{answer_version}`. Task bodies must still be idempotent, because a retried job can repeat side effects | `test_queueing_lock_prevents_duplicates` |
| Worker interruption and recovery | After a SIGKILL mid-job, the job stays `doing`. Worker heartbeats make it detectable through `get_stalled_jobs(seconds_since_heartbeat=…)`, and `retry_job` reschedules it to complete on another worker. **Recovery is not automatic:** we run a periodic `retry_stalled_jobs` task (every minute) | `test_recovery_after_worker_kill` |
| Cancellation | Queued jobs: `cancel_job_by_id` → `cancelled`, never executed. Running jobs: `cancel_job_by_id(abort=True)` → `aborted`. **Async tasks are aborted by asyncio cancellation; sync tasks must poll `context.should_abort()`.** Task code must be cancellation-safe (database work in transactions that roll back) | `test_cancel_and_abort` |
| Concurrent claiming | 300 jobs across two worker processes with concurrency 4: every job ran exactly once, and both workers participated | `test_concurrent_claiming_exactly_once` |
| Periodic jobs | `@app.periodic(cron=…)` with a queueing lock: two workers produced no duplicate ticks | `test_periodic_jobs` |
| Status and failure visibility | `procrastinate_jobs` (status, attempts, worker) and `procrastinate_events` (scheduled, started, failed, retried…) are queryable in SQL and through `job_manager.list_jobs`. The admin UI shows job status counts from these tables | `test_status_visibility` |
| Maintenance and security | Actively released (3.12.0 current). Dependencies: psycopg, psycopg-pool, asgiref, attrs, croniter, python-dateutil, packaging, typing-extensions, tzdata. All widely used. `croniter` is the dependency to watch, given its past maintenance uncertainty. Covered by the M9 dependency-scanning gate (P7) | `uv pip show` |

## Alternatives considered

These were assessed from their documented characteristics, not spiked:

| Option | Why not chosen |
|---|---|
| Custom `SKIP LOCKED` queue | D9 explicitly rejects building queue infrastructure just to reduce dependencies. Retries, heartbeats, periodic jobs and abort would all have to be rebuilt and tested |
| pgqueuer | A viable PostgreSQL queue, but its primary driver is asyncpg, while our stack uses psycopg 3 and SQLAlchemy. Transactional enqueue on the application's own connection is the deciding feature, and procrastinate demonstrated it here |
| Dramatiq + dramatiq-pg | Two layers, and a less active PostgreSQL broker |
| Celery or RQ | Need Redis or another broker (excluded) |

## Consequences and rules for task authors

1. Jobs are enqueued **in the same transaction** as the state change they relate to, through `configure(connection=<the SQLAlchemy session's psycopg connection>)`.
2. Job arguments contain **IDs only**, never customer or questionnaire content (A10, 06 §7).
3. Task bodies are idempotent and cancellation-safe. Async tasks may be cancelled at any `await`.
4. A periodic `retry_stalled_jobs` task recovers jobs from crashed workers (heartbeat timeout 30 s by default).
5. Finished job rows are pruned by a periodic task. Their retention is shorter than event retention, because the durable record of work is our own event log, not the queue table.
6. The procrastinate schema is installed and upgraded through Alembic migrations that execute the library's shipped SQL. Upgrades are deliberate, within the pinned major version.

## Revisit if

- Job throughput needs exceed a single PostgreSQL instance (not expected; A1/A2).
- procrastinate stops being maintained, or a dependency becomes an unpatched security risk.
