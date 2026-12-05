"""Spike tests for the job-queue decision (D9). Run: uv run pytest spikes/job_queue -q"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import procrastinate
import psycopg
import pytest

HERE = Path(__file__).parent
ADMIN_DSN = os.environ.get("SPIKE_ADMIN_DSN", "postgresql://postgres@localhost:5432/postgres")
os.environ.setdefault("SPIKE_DSN", "postgresql://postgres@localhost:5432/sqp_spike")
sys.path.insert(0, str(HERE))
import jq_app  # noqa: E402

DSN = jq_app.DSN


@pytest.fixture(scope="module", autouse=True)
def database():
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute("drop database if exists sqp_spike with (force)")
        c.execute("create database sqp_spike")
    with jq_app.app.open():
        jq_app.app.schema_manager.apply_schema()
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute(
            "create table spike_runs(id serial primary key, task text, key text, attempt int, "
            "pid int, at timestamptz default now())"
        )
    yield


@pytest.fixture(autouse=True)
def clean():
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute("truncate spike_runs; delete from procrastinate_jobs; delete from procrastinate_workers")
    yield


def q(sql: str, *args):
    with psycopg.connect(DSN, autocommit=True) as c:
        return c.execute(sql, args).fetchall()


def drain(**kw) -> None:
    """Run an in-process worker until the queue is empty."""

    async def run():
        async with jq_app.app.open_async():
            await jq_app.app.run_worker_async(queues=["spike"], wait=False, install_signal_handlers=False, **kw)

    asyncio.run(run())


def worker_proc(concurrency: int = 1, queues: str = "spike") -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(HERE / "jq_app.py"), str(concurrency), queues], env=os.environ.copy()
    )


def wait_until(pred, timeout=20.0, step=0.1):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return False


# 1. Durable, transactional enqueue: a job exists only if the enclosing transaction commits.
def test_transactional_enqueue_commit_and_rollback():
    with jq_app.app.open():
        with psycopg.connect(DSN) as conn:
            jq_app.record_once.configure(connection=conn).defer(key="rolled-back")
            conn.rollback()
        with psycopg.connect(DSN) as conn:
            jq_app.record_once.configure(connection=conn).defer(key="committed")
            conn.commit()
    rows = q("select args->>'key' from procrastinate_jobs where queue_name='spike'")
    assert rows == [("committed",)]


# 2. Retries with exponential backoff, then success; permanent failures end visibly as failed.
def test_retries_backoff_and_failure_visibility():
    with jq_app.app.open():
        jq_app.flaky.defer(key="k", fail_times=2)
        jq_app.always_fails.defer(key="p")
    # backoff means retries are scheduled in the future; drain repeatedly until done
    end = time.monotonic() + 30
    while time.monotonic() < end:
        drain()
        if q("select count(*) from procrastinate_jobs where queue_name='spike' and status in ('todo','doing')")[0][0] == 0:
            break
        time.sleep(0.5)
    attempts = [r[0] for r in q("select attempt from spike_runs where task='flaky' order by id")]
    assert attempts == [0, 1, 2]
    status = dict(q("select task_name, status::text from procrastinate_jobs where queue_name='spike'"))
    assert status == {"flaky": "succeeded", "always_fails": "failed"}
    # backoff observable in the event log: retry events scheduled with increasing delay
    ev = q(
        "select count(*) from procrastinate_events e join procrastinate_jobs j on j.id=e.job_id "
        "where j.task_name='flaky' and e.type='scheduled'"
    )[0][0]
    assert ev >= 2


# 3. Idempotent enqueue: a queueing lock rejects a duplicate while the first job waits.
def test_queueing_lock_prevents_duplicates():
    with jq_app.app.open():
        jq_app.record_once.configure(queueing_lock="gen:q1:v1").defer(key="a")
        with pytest.raises(procrastinate.exceptions.AlreadyEnqueued):
            jq_app.record_once.configure(queueing_lock="gen:q1:v1").defer(key="b")
    assert q("select count(*) from procrastinate_jobs where queue_name='spike'")[0][0] == 1


# 4. Concurrent claiming: two worker processes never execute the same job twice.
def test_concurrent_claiming_exactly_once():
    with jq_app.app.open():
        for i in range(300):
            jq_app.record_once.defer(key=str(i))
    procs = [worker_proc(4), worker_proc(4)]
    try:
        assert wait_until(lambda: q("select count(*) from spike_runs")[0][0] >= 300, timeout=60)
        time.sleep(1)
    finally:
        for p in procs:
            p.send_signal(signal.SIGTERM)
        for p in procs:
            p.wait(timeout=20)
    counts = q("select key, count(*) from spike_runs group by key having count(*) > 1")
    assert counts == []
    assert q("select count(distinct key) from spike_runs")[0][0] == 300
    assert len({r[0] for r in q("select distinct pid from spike_runs")}) == 2  # both workers participated


# 5. Worker interruption: SIGKILL mid-job leaves it 'doing'; heartbeat-based stall detection finds it,
#    and a retry completes it on another worker.
def test_recovery_after_worker_kill():
    with jq_app.app.open():
        jq_app.slow.defer(key="long", seconds=30)
    p = worker_proc(1)
    try:
        assert wait_until(lambda: q("select count(*) from spike_runs where task='slow:start'")[0][0] == 1)
        p.send_signal(signal.SIGKILL)
        p.wait(timeout=10)
    finally:
        if p.poll() is None:
            p.kill()
    assert q("select status::text from procrastinate_jobs where queue_name='spike'")[0][0] == "doing"

    async def recover():
        async with jq_app.app.open_async():
            stalled = []
            for _ in range(50):
                stalled = list(
                    await jq_app.app.job_manager.get_stalled_jobs(queue="spike", seconds_since_heartbeat=2)
                )
                if stalled:
                    break
                await asyncio.sleep(0.2)
            assert len(stalled) == 1
            for job in stalled:
                await jq_app.app.job_manager.retry_job(job)

    asyncio.run(recover())
    with psycopg.connect(DSN, autocommit=True) as c:  # shorten the job for the retry
        c.execute(
            "update procrastinate_jobs set args = jsonb_set(args, '{seconds}', '0.2') where queue_name='spike'"
        )
    drain()
    assert q("select status::text from procrastinate_jobs where queue_name='spike'")[0][0] == "succeeded"
    assert q("select count(*) from spike_runs where task='slow:done'")[0][0] == 1


# 6. Cancellation: queued jobs can be cancelled before running; running jobs can be aborted cooperatively.
def test_cancel_and_abort():
    with jq_app.app.open():
        todo_id = jq_app.record_once.defer(key="never")
        assert jq_app.app.job_manager.cancel_job_by_id(todo_id) is True
        running_id = jq_app.slow.defer(key="abort-me", seconds=30)
    p = worker_proc(1)
    try:
        assert wait_until(lambda: q("select count(*) from spike_runs where task='slow:start'")[0][0] == 1)
        with jq_app.app.open():
            assert jq_app.app.job_manager.cancel_job_by_id(running_id, abort=True) is True
        # Async tasks are aborted by asyncio cancellation (sync tasks must poll should_abort()).
        assert wait_until(
            lambda: q("select status::text from procrastinate_jobs where id=%s", running_id)[0][0] == "aborted"
        )
    finally:
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=20)
    assert q("select status::text from procrastinate_jobs where id=%s", todo_id)[0][0] == "cancelled"
    assert q("select count(*) from spike_runs where key='never'")[0][0] == 0
    assert q("select count(*) from spike_runs where task='slow:done'")[0][0] == 0


# 7. Periodic jobs: deferred by the worker on schedule, at most once per tick across workers.
def test_periodic_jobs():
    procs = [worker_proc(1, "periodic"), worker_proc(1, "periodic")]
    try:
        assert wait_until(lambda: q("select count(*) from spike_runs where task='tick'")[0][0] >= 3, timeout=30)
    finally:
        for p in procs:
            p.send_signal(signal.SIGTERM)
        for p in procs:
            p.wait(timeout=20)
    dupes = q("select key, count(*) from spike_runs where task='tick' group by key having count(*) > 1")
    assert dupes == []


# 8. Visibility: status, attempts and failures are queryable through the API.
def test_status_visibility():
    with jq_app.app.open():
        jid = jq_app.always_fails.defer(key="v")
    drain()
    drain()
    with jq_app.app.open():
        jobs = list(jq_app.app.job_manager.list_jobs(id=jid))
    assert jobs and jobs[0].status == "failed" and jobs[0].attempts == 3  # max_attempts counts retries
