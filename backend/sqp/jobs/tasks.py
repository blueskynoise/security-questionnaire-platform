"""Maintenance tasks. Feature tasks are added by later milestones."""

from __future__ import annotations

import asyncio
import logging

from procrastinate.jobs import Status

from sqp.core.maintenance import PRUNE_STATEMENTS
from sqp.jobs.app import FINISHED_JOB_RETENTION_DAYS, STALLED_AFTER_SECONDS, app

logger = logging.getLogger(__name__)
MAX_STALLED_ATTEMPTS = 3


@app.periodic(cron="* * * * *", periodic_id="retry_stalled_jobs")
@app.task(queue="periodic", queueing_lock="retry_stalled_jobs", pass_context=True)
async def retry_stalled_jobs(context, timestamp: int) -> int:  # type: ignore[no-untyped-def]
    """Recover jobs whose worker stopped heartbeating (procrastinate does not do this itself)."""
    manager = context.app.job_manager
    stalled = await manager.get_stalled_jobs(seconds_since_heartbeat=STALLED_AFTER_SECONDS)
    for job in stalled:
        if job.attempts >= MAX_STALLED_ATTEMPTS:
            # A job that keeps killing its worker is failed, not retried forever (review F16).
            await manager.finish_job(job, status=Status.FAILED, delete_job=False)
            logger.error(
                "stalled job failed after repeated attempts",
                extra={"job_id": job.id, "task": job.task_name, "attempts": job.attempts},
            )
            continue
        await manager.retry_job(job)
        logger.warning("retried stalled job", extra={"job_id": job.id, "task": job.task_name})
    return len(stalled)


@app.periodic(cron="17 3 * * *", periodic_id="prune_finished_jobs")
@app.task(queue="periodic", queueing_lock="prune_finished_jobs", pass_context=True)
async def prune_finished_jobs(context, timestamp: int) -> None:  # type: ignore[no-untyped-def]
    """Queue rows are not the durable record of work (our event log is), so they are kept briefly."""
    await context.app.job_manager.delete_old_jobs(
        nb_hours=FINISHED_JOB_RETENTION_DAYS * 24,
        include_failed=False,
        include_cancelled=True,
        include_aborted=True,
    )


@app.periodic(cron="23 * * * *", periodic_id="prune_auth_records")
@app.task(queue="periodic", queueing_lock="prune_auth_records", pass_context=True)
async def prune_auth_records(context, timestamp: int) -> None:  # type: ignore[no-untyped-def]
    for sql in PRUNE_STATEMENTS.values():
        await context.app.connector.execute_query_async(sql)


# --- M3: historical ingestion and normalization ------------------------------------------------------


@app.task(queue="history")
async def process_historical_document(document_id: str) -> str:
    from sqp.history.jobs import run_document_job

    return await asyncio.to_thread(run_document_job, document_id)


@app.task(queue="history")
async def run_normalization(run_id: str) -> str:
    from sqp.history.jobs import run_normalization_job

    return await asyncio.to_thread(run_normalization_job, run_id)


@app.task(queue="history")
async def build_library(run_id: str) -> str:
    from sqp.library.build import run_build_job

    return await asyncio.to_thread(run_build_job, run_id)


# --- M5: answer generation ---------------------------------------------------------------------------


@app.task(queue="generation")
async def generate_answers(run_id: str) -> str:
    from sqp.generation.jobs import run_generation_job

    return await asyncio.to_thread(run_generation_job, run_id)
