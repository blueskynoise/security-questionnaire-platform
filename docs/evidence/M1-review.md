# M1 — Independent review record

**Reviewed:** commit `113da12` (M1 as delivered).
**Reviewer:** a separate agent context, started with only the repository, the commit and a list of focus areas. It had no access to the implementation conversation, was told not to modify the repository, and was asked to confirm each finding with a probe or mutation run where possible.
**What this is not:** it is the same model family as the implementer, and it is not the product owner. Under D19 this record does **not** make M1 "Independently verified"; it is an independent-context review whose findings were then fixed and re-tested by the implementing agent.

Reviewer artifacts (probes, mutated copies, logs) were kept in the session scratchpad and are not committed. Every finding below that was fixed has a committed regression test that **fails when the fix is reverted** (mutation-checked where noted).

## Findings and resolution

Severity is the reviewer's. *Defect* means wrong behaviour or a wrong claim; *improvement* means a hardening that M1's requirements did not demand.

| # | Finding | Severity | Kind | Resolution | Regression test |
|---|---|---|---|---|---|
| F1 | A temporary password could be "changed" to itself, defeating the forced change | Medium | Defect | Fixed: the new password must differ from the current one (422 `password_reused`) | `test_review_regressions.py::test_temporary_password_cannot_be_kept` |
| F2 | Parallel login requests exceeded the per-account limit (19 password checks against a limit of 5) | Medium | Defect | Fixed: attempts are serialized per account and per source with transaction-scoped advisory locks (fixed order, so no deadlock) | `::test_parallel_guessing_cannot_exceed_account_limit` — 30 parallel guesses → exactly 5 password checks. Mutation (lock removed) fails |
| F3 | A restore revived people deactivated, and passwords changed, after the backup; the docs claimed revoking sessions prevented this | Medium | Defect (wrong claim) | Fixed: restore revokes all sessions **and suspends sign-in for everyone**, with an audit event per person; recovery through `python -m sqp reset-admin`; claim corrected in `docs/operations/backup-restore.md` (G1) | `test_backup_restore.py` runs the real `ops/backup.sh` and `ops/restore.sh`: a person deactivated after the backup cannot sign in after restore; no open sessions; events recorded; restore into a non-empty DB refused |
| F4 | `SQP_FORWARDED_ALLOW_IPS` was not passed through Compose; behind a proxy all clients share one source, so 20 failures block everyone; `*` would let clients bypass the per-source limit | Medium | Defect | Fixed: passed through in both Compose files with guidance; the app refuses to start with `*` (G5). The shared-source availability risk behind a misconfigured proxy remains a documented operational requirement | `::test_wildcard_forwarded_allow_ips_refused` |
| F5 | Two admins demoting each other concurrently could leave zero admins | Low (high impact) | Defect | Fixed: person updates are serialized with an advisory lock, so the last-admin count sees committed state | `::test_two_admins_cannot_demote_each_other_concurrently` forces the interleaving with a barrier inside the count. Mutation (lock removed) fails |
| F6 | Absolute session expiry had no test (removing the check left all tests green) | Low | Test gap | Test added | `::test_absolute_expiry_alone_ends_session` |
| F7 | Threat-model T12 "session rotation on privilege change" was not implemented | Low | Defect vs T12 | Fixed: password change replaces the current session (new token and CSRF value); a role increase signs the person out (G3) | `::test_password_change_rotates_current_session`, `::test_role_increase_requires_new_sign_in` |
| F8 | The failed-login counter never decayed; admin reset did not clear the ledger | Low | Defect | Fixed: lockout is derived from the windowed ledger only (`failed_attempts` column dropped, migration 0002); admin password reset clears that account's ledger | `::test_failures_outside_window_do_not_lock`, `::test_lockout_is_distinct_from_rate_limit`, `::test_admin_reset_clears_failure_ledger` |
| F9 | No break-glass administrator recovery | Low | Improvement | Done, because F3's fix needs it: `python -m sqp reset-admin --email … [--grant-admin]` (operator-only; `--grant-admin` only when no active admin exists; audited) (G2) | `::test_reset_admin_recovers_sign_in` |
| F10 | Plain Starlette or websocket routes under `/api` escaped the declaration check; the OpenAPI schema was served unauthenticated | Low | Improvement | Done: any non-`APIRoute` under `/api` fails start-up; the schema is no longer served (G4) | `::test_plain_starlette_route_under_api_fails_startup`, `::test_openapi_schema_not_served` |
| F11 | The SPA did not react to a session ending mid-use; the forced password-change page had no sign-out | Low | Defect (usability) | Fixed: a global query/mutation error handler refreshes the session on 401; sign-out added to the password-change page | `e2e/m1.spec.ts` "a session that ends mid-use returns to sign-in…". Mutation (handler removed) fails |
| F12 | Signing in again did not revoke the session cookie already held | Low | Improvement | Done | `::test_sign_in_revokes_previous_cookie_session` |
| F13 | Idempotency fingerprints were unsalted SHA-256 of bodies that can contain temporary passwords | Low | Improvement | Done: HMAC with the secret key | `::test_idempotency_fingerprint_is_keyed` |
| F14 | Event integrity relies on an UPDATE trigger; the application role could DELETE/TRUNCATE events or disable the trigger; workspace environment trigger covers UPDATE only; environment check only at start-up | Info | Known limitation | Documented: separate retention role scheduled for M9 (09 M9, D26). Compatibility with future retention confirmed (DELETE allowed, no foreign keys) | — |
| F15 | `backup.sh` created the backup directory before `umask 077` | Info | Defect (minor) | Fixed; `PGPASSFILE` recommended over a password in `PG_DSN` | `test_backup_restore.py` asserts mode 0700 |
| F16 | Stalled jobs were retried forever | Info | Improvement | Done: failed after 3 stalled attempts (G6) | Covered by the worker spike behaviour only; no new automated test (procrastinate internals) — recorded as a limitation |
| F17 | Argon2 on every unauthenticated login (memory DoS surface); images and Actions pinned by tag, not digest | Info | Known limitation | Documented for M9 (dependency and container hardening, P7) | — |
| F18 | Some tests weaker than they looked (loops over possibly empty lists; temp-password check on one route; deactivation test passing without revocation; lockout indistinguishable from rate limit) | Info | Test quality | Strengthened: temp-password enforcement checked on **every** protected route; deactivation asserts no open session rows; lockout tested with the ledger cleared | `::test_temporary_password_blocks_every_protected_route`, `::test_deactivation_marks_sessions_revoked`, `::test_lockout_is_distinct_from_rate_limit` |

## Regression tests for the defects reported fixed in M1

| M1 defect | Regression test (reviewer's verdict) |
|---|---|
| Route walk vacuous under FastAPI 0.165 | Yes — mutation removing recursion and cross-check fails |
| Idempotency key reused in the add-person dialog | Yes, end-to-end only — mutation fails |
| Stale shell after sign-out | Yes, end-to-end only — mutation fails |
| TanStack Table render loop | Yes — mutation fails (74 renders > 10) |
| Restore revives revoked sessions | **No** at review time → now covered by `test_backup_restore.py` |

## Areas the reviewer checked and found sound

Session token generation and storage, cookie attributes, idle and absolute expiry, revocation on logout, deactivation and login-disable; CSRF (constant-time compare, Origin check, custom header on public mutations); account-enumeration resistance; the authorization policy table and the central temporary-password gate; setup race handling; demo/production separation (INV-11); event deduplication and payload content guard; SPA static-file traversal safety; security headers; non-root container; restore empty-target and checksum checks; the job-queue spike's evidence.
