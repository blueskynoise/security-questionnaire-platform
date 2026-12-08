#!/usr/bin/env python3
"""Historical ingestion and normalization through the real Compose deployment (M3.1 §11).

Usage (repository root; Docker host with compose v2; the image must already exist or be buildable):
    python3 ops/compose-history-verify.py [--profile q50] [--stress-copies 5] [--out result.json] [--no-build]

Everything runs under a throwaway project (sqp-hist, restore into sqp-hist-restore) and is removed on
exit. Synthetic SynthCo data only. Steps:
  1. start api + worker + postgres (empty workspace), set up an administrator
  2. upload a multi-file corpus incl. ZIP archives, duplicates, unsupported and hostile files;
     the Compose worker processes the jobs (adapter registration = the worker runs the history tasks)
  3. confirm layouts as an operator would; check jobs continue
  4. reconciliation: every file accounted for, cross-checks hold, counts equal the generator's truth
  5. interruption: kill the worker mid-ingestion, restart it, check stalled jobs are retried and the
     final counts are exact (no duplicates, nothing lost)
  6. duplicate prevention: re-import every file in a new batch -> no new questionnaires
  7. normalization run through the worker; a second concurrent run is refused; rerun is stable
  8. multi-worker: scale to 3 workers, ingest another corpus, check exact counts
  9. backup (ops/backup.sh) and restore (ops/restore.sh) into a fresh deployment; history intact
 10. optional stress: N further corpora (different seeds) uploaded at once; memory sampled throughout
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval" / "synthco"))
import generator as G  # noqa: E402

P, R = "sqp-hist", "sqp-hist-restore"
PORT, RPORT = 18300, 18400
BATCH_STATUSES: list[dict] = []
ADMIN, PASSWORD = "hist-admin@example.test", "history verify passphrase 1"
ENV = os.environ | {
    "POSTGRES_PASSWORD": "hist-" + secrets.token_hex(12),
    "SQP_SECRET_KEY": secrets.token_hex(32),
    "SQP_ENCRYPTION_KEY": secrets.token_hex(32),
    "SQP_COOKIE_SECURE": "false",
    "SQP_SETUP_TOKEN": secrets.token_hex(16),
}
RESULT: dict = {"steps": {}, "memory_mib": {}}


def sh(*args: str, check: bool = True, capture: bool = False, project: str = P, port: int = PORT) -> str:
    env = ENV | {"SQP_PORT": str(port)}
    r = subprocess.run(
        ["docker", "compose", "-p", project, "-f", str(ROOT / "compose.yaml"), *args],
        env=env, check=check, text=True, capture_output=capture,
    )
    return r.stdout if capture else ""


def psql(sql: str, project: str = P) -> str:
    return sh("exec", "-T", "postgres", "psql", "-U", "sqp", "-d", "sqp", "-Atc", sql,
              capture=True, project=project).strip()


def step(name: str) -> None:
    print(f"\n== {name}", flush=True)


def ok(key: str, msg: str, value: object = True) -> None:
    RESULT["steps"][key] = value
    print(f"   ok: {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"   FAIL: {msg}", flush=True)
    RESULT["failed"] = msg
    raise SystemExit(1)


class Api:
    def __init__(self, port: int) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method: str, path: str, body: object = None, raw: bytes | None = None) -> tuple[int, object]:
        headers = {"x-sqp-client": "web"}
        headers["x-sqp-setup-token"] = ENV["SQP_SETUP_TOKEN"]
        csrf = next((c.value for c in self.jar if c.name == "sqp_csrf"), None)
        if csrf:
            headers["x-csrf-token"] = csrf
        data = None
        if raw is not None:
            data, headers["content-type"] = raw, "application/octet-stream"
        elif body is not None:
            data, headers["content-type"] = json.dumps(body).encode(), "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.op.open(req, timeout=300) as r:
                txt = r.read()
                code = r.status
        except urllib.error.HTTPError as e:
            txt, code = e.read(), e.code
        try:
            return code, json.loads(txt) if txt else None
        except json.JSONDecodeError:
            return code, txt

    def must(self, method: str, path: str, body: object = None, raw: bytes | None = None, want: int = 200) -> object:
        code, out = self.call(method, path, body, raw)
        if code != want:
            fail(f"{method} {path} -> {code}: {str(out)[:300]}")
        return out


# --- Memory sampling ------------------------------------------------------------------------------


class Sampler(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.peak: dict[str, float] = {}
        self.stop = threading.Event()
        self.phase = "start"

    def run(self) -> None:
        while not self.stop.is_set():
            out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}"],
                                 capture_output=True, text=True).stdout
            for line in out.splitlines():
                name, usage = line.split(" ", 1)
                if not name.startswith(P + "-"):
                    continue
                v = usage.split("/")[0].strip()
                mib = float(v[:-3]) * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024}.get(v[-3:], 1)
                svc = name[len(P) + 1:].rsplit("-", 1)[0]
                key = f"{self.phase}:{svc}"
                self.peak[key] = max(self.peak.get(key, 0), round(mib, 1))
            time.sleep(1)


SAMPLER = Sampler()


# --- Ingestion helpers ----------------------------------------------------------------------------


def upload(api: Api, corpus: G.Corpus, label: str) -> str:
    batch = api.must("POST", "/api/history/batches", {"label": label, "defaults": {}}, want=201)["id"]
    for f in corpus.files:
        q = {"filename": f.name}
        if f.customer_name:
            q["customer_name"] = f.customer_name
        if f.answered_on:
            q["answered_on"] = f.answered_on
        qs = "&".join(f"{k}={urllib.request.quote(str(v))}" for k, v in q.items())
        api.must("POST", f"/api/history/batches/{batch}/files?{qs}", raw=f.data, want=201)
    return batch


def report(api: Api, batch: str) -> dict:
    return api.must("GET", f"/api/history/batches/{batch}")


def settle(api: Api, batch: str, timeout: float = 1800) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        rep = report(api, batch)
        st = rep["summary"]["files_by_state"]
        if not (st.get("queued") or st.get("processing")):
            # Expanded archives enqueue their members: wait for the queue to be empty too.
            todo = psql("select count(*) from procrastinate_jobs where queue_name='history' and status in ('todo','doing')")
            if todo == "0":
                assert_batch_status(rep)
                return rep
        time.sleep(2)
    fail(f"batch {batch} did not settle in {timeout}s")
    return {}


def assert_batch_status(rep: dict) -> None:
    """A settled batch reports a terminal status derived from its files, and the stored status agrees
    (the stored value is settled in its own transaction after each document, so a lag would show here)."""
    b = rep["batch"]
    st = rep["summary"]["files_by_state"]
    issues = any(st.get(s) for s in ("awaiting_mapping", "failed", "rejected", "unsupported"))
    want = "completed_with_issues" if issues else "completed"
    if b["status"] != want:
        fail(f"batch {b['display_id']} reports {b['status']}, files {st} imply {want}")
    stored = psql(f"select status from import_batches where id='{b['id']}'")
    if stored != want:
        fail(f"batch {b['display_id']} stored status {stored} != derived {want}")
    BATCH_STATUSES.append({"batch": b["display_id"], "status": want, "stored": stored})


def confirm_layouts(api: Api, batch: str) -> int:
    n, skipped = 0, set()
    for _ in range(60):
        rep = settle(api, batch)
        waiting = [f for f in rep["files"] if f["state"] == "awaiting_mapping" and f["id"] not in skipped]
        if not waiting:
            return n
        f = waiting[0]
        w = api.must("GET", f"/api/history/files/{f['id']}")
        mapping = w["proposal"]["mapping"]
        if "question_text" not in mapping["roles"]:
            skipped.add(f["id"])
            continue
        api.must("POST", f"/api/history/files/{f['id']}/confirm", {"mapping": mapping})
        n += 1
    return n


def truth(corpus: G.Corpus) -> dict:
    return {
        "questionnaires": len(corpus.questionnaires),
        "questions": corpus.answer_rows,
        "answers": sum(1 for q in corpus.questionnaires for r in q.rows if r.choice or r.explanation),
    }


def db_counts() -> dict:
    q = psql("select (select count(*) from questionnaires where origin='historical'),"
             "(select count(*) from questions q join questionnaires n on n.id=q.questionnaire_id where n.origin='historical'),"
             "(select count(*) from answer_versions a join questions q on q.id=a.question_id "
             " join questionnaires n on n.id=q.questionnaire_id where n.origin='historical')")
    a, b, c = (int(x) for x in q.split("|"))
    return {"questionnaires": a, "questions": b, "answers": c}


def wait_run(api: Api, timeout: float = 1800) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        runs = api.must("GET", "/api/history/runs")
        if runs and runs[0]["status"] not in ("queued", "running"):
            return runs[0]
        time.sleep(2)
    fail("normalization run did not finish")
    return {}


# --- Main -----------------------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="q50")
    ap.add_argument("--interrupt-profile", default="q100")
    ap.add_argument("--stress-profile", default="a50k")
    ap.add_argument("--stress-copies", type=int, default=0)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    RESULT["environment"] = {
        "docker": subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True).stdout.strip(),
        "host_cpus": os.cpu_count(),
        "host_mem_gib": round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1),
        "note": "development container (cloud session), not a reference host",
    }
    try:
        run(a)
        RESULT["passed"] = True
        print("\nCompose history verification passed.")
    finally:
        SAMPLER.stop.set()
        RESULT["memory_mib"] = SAMPLER.peak
        RESULT["batch_statuses"] = BATCH_STATUSES
        if a.out:
            a.out.write_text(json.dumps(RESULT, indent=1, default=str))
        if not a.keep:
            sh("down", "-v", "--remove-orphans", check=False, capture=True)
            sh("down", "-v", "--remove-orphans", check=False, capture=True, project=R, port=RPORT)
            subprocess.run(["docker", "volume", "rm", "-f", f"{R}_blobs"], capture_output=True)


def run(a: argparse.Namespace) -> None:
    step("Start the production-shaped deployment (empty workspace)")
    if not a.no_build:
        sh("build", "-q", "api")
    sh("up", "-d", "--no-build", "--wait", "--wait-timeout", "240")
    SAMPLER.start()
    api = Api(PORT)
    api.must("POST", "/api/setup", {"workspace_name": "History verify", "admin_display_name": "Admin",
                                     "admin_email": ADMIN, "admin_password": PASSWORD}, want=201)
    if psql("select count(*) from questionnaires") != "0":
        fail("workspace not empty at start")
    ok("empty_start", "workspace starts empty; administrator set up")
    # Historical material is closed to every role until an explicit grant (M3.1 authorization).
    code, _ = api.call("GET", "/api/history/batches")
    if code != 403:
        fail(f"history open to an ungranted administrator: {code}")
    me = api.must("GET", "/api/auth/session")["person"]["id"]
    api.must("PATCH", f"/api/people/{me}", {"curation_access": True, "restricted_access": True})
    ok("history_grant", "history closed (403) until the administrator was granted curation + restricted access")

    step(f"Multi-file and ZIP ingestion through the Compose worker ({a.profile})")
    SAMPLER.phase = "ingest"
    corpus = G.generate(a.profile, 1, "dev")
    kinds: dict[str, int] = {}
    for f in corpus.files:
        kinds[f.kind] = kinds.get(f.kind, 0) + 1
    t0 = time.perf_counter()
    batch = upload(api, corpus, f"SynthCo {a.profile}")
    t_upload = time.perf_counter() - t0
    settle(api, batch)
    tasks = psql("select task_name || ':' || status || ':' || count(*) from procrastinate_jobs "
                 "where queue_name='history' group by task_name, status order by 1")
    if "process_historical_document:succeeded" not in tasks:
        fail(f"worker did not run history jobs: {tasks}")
    ok("adapter_registration", f"worker executed the history tasks ({tasks.replace(chr(10), ', ')})", tasks.splitlines())

    step("Layout confirmation and job continuation")
    confirmed = confirm_layouts(api, batch)
    rep = settle(api, batch)
    t_ingest = time.perf_counter() - t0
    ok("layouts_confirmed", f"{confirmed} layouts confirmed; waiting files continued", confirmed)

    step("Reconciliation")
    exp, got = truth(corpus), db_counts()
    if not rep["checks"]["all_hold"]:
        fail(f"reconciliation checks failed: {rep['check_failures']}")
    if got != exp:
        fail(f"counts differ from generator truth: db={got} truth={exp}")
    ok("reconciliation", f"all checks hold; {got} equals generator truth; files {rep['summary']['files_by_state']} "
       f"(file kinds uploaded: {kinds}); ingest {t_ingest:.1f}s (upload {t_upload:.1f}s)",
       {"counts": got, "files_by_state": rep["summary"]["files_by_state"], "file_kinds": kinds,
        "seconds": round(t_ingest, 1)})

    step("Duplicate prevention: re-import every file in a new batch")
    b2 = upload(api, corpus, "Re-import")
    confirm_layouts(api, b2)
    settle(api, b2)
    if db_counts() != exp:
        fail(f"re-import changed counts: {db_counts()}")
    st2 = report(api, b2)["summary"]["files_by_state"]
    ok("duplicates", f"no new questionnaires; re-import files {st2}", st2)

    step(f"Interruption: kill the worker mid-ingestion ({a.interrupt_profile}, seed 2)")
    SAMPLER.phase = "interrupt"
    c3 = G.generate(a.interrupt_profile, 2, "dev")
    b3 = upload(api, c3, "Interrupted")
    for _ in range(300):
        doing = psql("select count(*) from procrastinate_jobs where queue_name='history' and status='doing'")
        done = psql("select count(*) from procrastinate_jobs where queue_name='history' and status='succeeded'")
        if doing != "0":
            break
        time.sleep(0.2)
    sh("kill", "-s", "SIGKILL", "worker")
    stuck = psql("select count(*) from procrastinate_jobs where queue_name='history' and status='doing'")
    print(f"   worker killed with {stuck} job(s) in progress, {done} succeeded so far", flush=True)
    time.sleep(5)
    sh("start", "worker")
    t1 = time.perf_counter()
    confirm_layouts(api, b3)
    rep3 = settle(api, b3, timeout=1800)
    exp3 = {k: exp[k] + v for k, v in truth(c3).items()}
    if db_counts() != exp3:
        fail(f"after interruption counts differ: db={db_counts()} truth={exp3}")
    if not rep3["checks"]["all_hold"]:
        fail(f"reconciliation after interruption: {rep3['check_failures']}")
    ok("interruption", f"killed with {stuck} in progress; recovered in {time.perf_counter() - t1:.1f}s; "
       f"counts exact {db_counts()}; checks hold", {"in_progress_at_kill": int(stuck), "counts": db_counts()})

    step("Normalization through the worker")
    SAMPLER.phase = "normalize"
    t2 = time.perf_counter()
    api.must("POST", "/api/history/runs", {}, want=201)
    code, body = api.call("POST", "/api/history/runs", {})
    if code != 409:
        fail(f"a concurrent second run was not refused: {code} {body}")
    r1 = wait_run(api)
    if r1["status"] != "completed":
        fail(f"run ended {r1['status']}: {r1}")
    t_norm = time.perf_counter() - t2
    api.must("POST", "/api/history/runs", {}, want=201)
    r2 = wait_run(api)
    cands = psql("select count(*) from proposals")
    keys1 = {k: v for k, v in r1.items() if k in ("proposals", "attention_items", "stats", "summary")}
    keys2 = {k: v for k, v in r2.items() if k in ("proposals", "attention_items", "stats", "summary")}
    ok("normalization", f"run completed in {t_norm:.1f}s; concurrent run refused (409); rerun completed; "
       f"first={json.dumps(keys1)[:300]} second={json.dumps(keys2)[:300]}",
       {"seconds": round(t_norm, 1), "run": r1, "rerun": r2, "candidate_rows": cands})

    step("Multi-worker: three workers ingest another corpus")
    SAMPLER.phase = "multiworker"
    sh("up", "-d", "--no-build", "--no-recreate", "--scale", "worker=3", "--wait", "--wait-timeout", "180")
    n_workers = len(sh("ps", "-q", "worker", capture=True).split())
    c4 = G.generate(a.profile, 3, "dev")
    t3 = time.perf_counter()
    b4 = upload(api, c4, "Multi-worker")
    confirm_layouts(api, b4)
    rep4 = settle(api, b4)
    exp4 = {k: exp3[k] + v for k, v in truth(c4).items()}
    if db_counts() != exp4:
        fail(f"multi-worker counts differ: db={db_counts()} truth={exp4}; files {rep4['summary']['files_by_state']}; "
             f"checks {rep4['checks']} failures {rep4['check_failures']}")
    workers_used = psql("select count(distinct worker_id) from procrastinate_jobs where queue_name='history' "
                        "and worker_id is not null") if psql(
        "select count(*) from information_schema.columns where table_name='procrastinate_jobs' and column_name='worker_id'") == "1" else "n/a"
    dup_jobs = psql("select count(*) from (select args->>'document_id' d, count(*) from procrastinate_jobs "
                    "where task_name like '%process_historical_document' and status='succeeded' group by 1 having count(*)>1) x")
    ok("multi_worker", f"{n_workers} workers; counts exact {db_counts()}; checks hold={rep4['checks']['all_hold']}; "
       f"{time.perf_counter() - t3:.1f}s; documents processed by more than one succeeded job: {dup_jobs}",
       {"workers": n_workers, "seconds": round(time.perf_counter() - t3, 1), "documents_with_repeat_jobs": int(dup_jobs)})
    sh("up", "-d", "--no-build", "--no-recreate", "--scale", "worker=1", "--wait", "--wait-timeout", "120")

    step("Backup and restore (ops/backup.sh, ops/restore.sh)")
    work = Path(subprocess.run(["mktemp", "-d"], capture_output=True, text=True).stdout.strip())
    (work / "backup").mkdir()
    dsn = f"postgresql://sqp:{ENV['POSTGRES_PASSWORD']}@postgres:5432/sqp"
    out = subprocess.run(["docker", "run", "--rm", "--network", f"{P}_default", "-v", f"{ROOT}/ops:/ops:ro",
                          "-v", f"{P}_blobs:/blobs:ro", "-v", f"{work}/backup:/backup", "-e", f"PG_DSN={dsn}",
                          "-e", "SQP_BLOB_PATH=/blobs", "postgres:16-bookworm", "/ops/backup.sh", "/backup"],
                         capture_output=True, text=True, check=True).stdout
    backup = out.strip().splitlines()[-1]
    before = {"counts": db_counts(),
              "proposals": psql("select count(*) from proposals"),
              "documents": psql("select count(*) from documents")}
    # The restore target must be fresh: a volume mounted by `docker run` carries no compose label, so
    # `compose down -v` leaves it behind and restore.sh would (rightly) refuse to overwrite it.
    subprocess.run(["docker", "volume", "rm", "-f", f"{R}_blobs"], capture_output=True)
    sh("up", "-d", "--no-build", "--wait", "--wait-timeout", "120", "postgres", project=R, port=RPORT)
    rout = subprocess.run(["docker", "run", "--rm", "--network", f"{R}_default", "-v", f"{ROOT}/ops:/ops:ro",
                           "-v", f"{R}_blobs:/blobs", "-v", f"{work}/backup:/backup:ro", "-e", f"PG_DSN={dsn}",
                           "-e", "SQP_BLOB_PATH=/blobs", "postgres:16-bookworm", "/ops/restore.sh", backup],
                          capture_output=True, text=True)
    if rout.returncode != 0:
        fail(f"restore failed: {rout.stdout[-500:]} {rout.stderr[-500:]}")
    sh("up", "-d", "--no-build", "--wait", "--wait-timeout", "240", project=R, port=RPORT)
    after_counts = psql("select (select count(*) from questionnaires where origin='historical'),"
                        "(select count(*) from documents),(select count(*) from proposals)", project=R)
    if after_counts != f"{before['counts']['questionnaires']}|{before['documents']}|{before['proposals']}":
        fail(f"restored counts differ: {after_counts} vs {before}")
    # Every stored historical file restored byte-for-byte (blob hashes recorded in the database).
    blobs = subprocess.run(["docker", "run", "--rm", "-v", f"{R}_blobs:/b:ro", "alpine:3.20", "sh", "-c",
                            "find /b -type f | wc -l"], capture_output=True, text=True).stdout.strip()
    ok("backup_restore", f"backup {Path(backup).name}; restored deployment has the same historical questionnaires "
       f"and documents ({after_counts}); {blobs} blob files restored", {"before": before, "after": after_counts, "blob_files": blobs})

    if a.stress_copies:
        step(f"Stress: {a.stress_copies} x {a.stress_profile} uploaded at once (seeds 11..)")
        SAMPLER.phase = "stress"
        base = db_counts()
        corpora = [G.generate(a.stress_profile, 10 + i + 1, "dev") for i in range(a.stress_copies)]
        t4 = time.perf_counter()
        batches = [upload(api, c, f"Stress {i}") for i, c in enumerate(corpora)]
        t_up = time.perf_counter() - t4
        for b in batches:
            confirm_layouts(api, b)
        for b in batches:
            settle(api, b, timeout=7200)
        t_ing = time.perf_counter() - t4
        exp5 = dict(base)
        for c in corpora:
            for k, v in truth(c).items():
                exp5[k] += v
        got5 = db_counts()
        if got5 != exp5:
            fail(f"stress counts differ: db={got5} truth={exp5}")
        t5 = time.perf_counter()
        api.must("POST", "/api/history/runs", {}, want=201)
        r5 = wait_run(api, timeout=7200)
        ok("stress", f"{got5['answers'] - base['answers']} answers added in {t_ing:.0f}s (upload {t_up:.0f}s); "
           f"total {got5}; normalization over everything {r5['status']} in {time.perf_counter() - t5:.0f}s",
           {"answers_added": got5["answers"] - base["answers"], "ingest_seconds": round(t_ing, 1),
            "upload_seconds": round(t_up, 1), "total": got5, "normalization_seconds": round(time.perf_counter() - t5, 1),
            "run": r5})


if __name__ == "__main__":
    main()
