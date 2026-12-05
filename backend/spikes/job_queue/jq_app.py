"""Spike: procrastinate evaluated against the D9 criteria (docs/adr/0001-job-queue.md).

Tasks record their executions in `spike_runs` so tests can assert exactly-once
claiming, retry attempts and abort behaviour from the database alone.
"""

from __future__ import annotations

import asyncio
import os
import time

import procrastinate
import psycopg

DSN = os.environ.get("SPIKE_DSN", "postgresql://postgres@localhost:5432/sqp_spike")

app = procrastinate.App(connector=procrastinate.PsycopgConnector(conninfo=DSN))


def record(task: str, key: str, attempt: int, pid: int) -> None:
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            "insert into spike_runs(task, key, attempt, pid) values (%s, %s, %s, %s)",
            (task, key, attempt, pid),
        )


@app.task(name="record_once", queue="spike")
def record_once(key: str) -> None:
    record("record_once", key, 0, os.getpid())


@app.task(
    name="flaky",
    queue="spike",
    pass_context=True,
    retry=procrastinate.RetryStrategy(max_attempts=5, exponential_wait=1),
)
def flaky(context: procrastinate.JobContext, key: str, fail_times: int) -> None:
    attempt = context.job.attempts
    record("flaky", key, attempt, os.getpid())
    if attempt < fail_times:
        raise RuntimeError(f"planned failure {attempt}")


@app.task(name="always_fails", queue="spike", retry=procrastinate.RetryStrategy(max_attempts=2))
def always_fails(key: str) -> None:
    record("always_fails", key, 0, os.getpid())
    raise RuntimeError("permanent failure")


@app.task(name="slow", queue="spike", pass_context=True)
async def slow(context: procrastinate.JobContext, key: str, seconds: float) -> None:
    record("slow:start", key, context.job.attempts, os.getpid())
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if context.should_abort():
            record("slow:aborted", key, context.job.attempts, os.getpid())
            raise procrastinate.exceptions.JobAborted()
        await asyncio.sleep(0.1)
    record("slow:done", key, context.job.attempts, os.getpid())


@app.periodic(cron="* * * * * *", periodic_id="tick")  # every second (6-field cron)
@app.task(name="tick", queue="periodic", queueing_lock="tick")
def tick(timestamp: int) -> None:
    record("tick", str(timestamp), 0, os.getpid())


def main() -> None:  # used by subprocess workers
    import sys

    concurrency = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    queues = sys.argv[2].split(",") if len(sys.argv) > 2 else ["spike"]
    with app.open():
        app.run_worker(
            queues=queues,
            concurrency=concurrency,
            update_heartbeat_interval=0.5,
            stalled_worker_timeout=2,
            install_signal_handlers=True,
        )


if __name__ == "__main__":
    main()
