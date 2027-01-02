# X10 — Deployment of the answer library release

Status: **deployed** on 2027-01-02. The real AI provider is **not** tested yet: that is
`docs/evaluation/stage-1-handoff.md`. Synthetic data only.

| | Before | After |
|---|---|---|
| Release | `d6a3850` | `2a8065d`, merge commit of the reviewed head `950c68d` (same files) |
| Database | 0011, PostgreSQL 18.7 | 0016 |
| CI | 10 of 10 checks on `950c68d` | 5 of 5 jobs on `main` |
| `web`, `worker` | Running | Running on the new release since 20:28 UTC |

The health check of the new `web` passed ten seconds before the old one stopped.

## Backup

- Railway backup *Before PR 5 (0011 to 0016)*, 2027-01-02 19:57 UTC, 1,181 MB, no expiry date. Completed.
- **The data restores.** Twelve minutes later, a full dump of the same database was restored into an empty PostgreSQL 18
  server. Every table had the same number of rows and the same fingerprint as production.
- **The migration was rehearsed on that copy** before the merge: 0011 to 0016 in half a second. No existing row changed.
- **Not proven:** that Railway's own *Restore* works on this backup. It replaces the volume of the live database, so it
  wasn't tried. The dump was deleted with the temporary server.

## Data before and after

Counts and fingerprints (MD5 over all rows) of 46 tables, 26,399 rows, were identical before and after. Left out: sessions, login
attempts, passwords and the job queue, and the columns that the migration adds.

| | Before | After |
|---|---|---|
| Past questionnaires / open questionnaires | 40 / 1 | same |
| Questions / answers | 3,766 / 3,763 | same |
| Answers marked as restricted | 355 | same |
| Statements in the library, approved | 1, with both approvals | same |
| Suggestions, all undecided | 501 | same, now shown as 501 decisions |
| AI processing holds | QN-0041 and KN-0001 | both active |
| Permissions for AI, one by one | 1 questionnaire, 1 statement | same; no general permission was added |
| AI requests so far | 3, about $0.02 | same; the release sent nothing |

**Decisions made from a bare "No":** none. No statement in the library rests on one. Six of the 501 open suggestions do.
The next *Update answer library* replaces them, so don't accept suggestions before it has run.

## AI configuration

| | |
|---|---|
| Connection | Anthropic, `claude-opus-5-5`, key from `ANTHROPIC_API_KEY` |
| Turned on for | Answering questionnaires. Building the library is off |
| What it may read | Only what was allowed one by one |
| Limit of the deployment | **$10** a month, on `web` and `worker` |
| Limit of the workspace | $20 a month, set with an earlier release. It has no effect above $10 |

The release enforces $10, and *Usage* says so. The $20 still stands in Settings → AI → Advanced. A new value above $10 is refused.

## Going back

Railway's *Rollback* button doesn't work for this one release. Follow `docs/operations/railway.md` §2b with this merge commit:

```bash
git revert -m 1 --no-commit 2a8065de8522161942a5e985d80aaf2c15db9730
git checkout 2a8065de8522161942a5e985d80aaf2c15db9730 -- backend/sqp/cli.py backend/sqp/migrations/env.py
git commit -m "Go back to the release before the answer library; keep the newer database"
```

## How it was checked

A temporary service in the production environment read the database in read-only transactions, and was deleted afterwards.
