# Evaluation deployment on Railway

This is the procedure for a **synthetic-data evaluation** deployment. At your request, the services
were configured in your own Railway project through the Railway connector (§2). You pay for it and
supply the secrets and the Anthropic key yourself. Use the `demo` environment, which labels the app as holding synthetic data and enables the
scenario tools. Do not load real company questionnaires, customer information or confidential records.

## 1. Architecture

| Railway service | Source | Start command | Notes |
|---|---|---|---|
| `Postgres` | Railway PostgreSQL template | — | the only stateful service; original files live in it too (`SQP_BLOB_BACKEND=postgres`), so no volume is needed |
| `web` | this repository, `Dockerfile` | the image default: migrate, then uvicorn on `$PORT` | health check `/api/health` (timeout 120 s), restart on failure (5) |
| `worker` | this repository, same `Dockerfile` | `sh -c 'python -m sqp check-env && exec python -m sqp worker'` | restart on failure (5); runs imports, normalization and AI drafting jobs; no public domain |

Both app services use the same image, and the `web` service applies migrations at start. HTTPS comes
from Railway's edge on the generated `*.up.railway.app` domain (or your custom domain).
`.railway/railway.ts` describes this setup as Railway Infrastructure as Code (Config as Code files such
as `railway.json` are deprecated by Railway and not used). Secrets in it are `preserve()`, so applying
it never overwrites values set in the dashboard.

## 2. Status and your actions

Already configured in the Railway project **Security Questionnaire** (environment `production`):
PostgreSQL (`Postgres`), `web` and `worker` from branch `main` (see §2a), all non-secret variables, the
health check and restart policies, and the domain `https://web-production-5d7e8e47.up.railway.app`.

Your actions, in order:

1. **Fill in the shared variables** (project → `production` → Variables → Shared Variables). They are
   empty on purpose; `web` and `worker` reference them as `${{shared.NAME}}`:
   - `SQP_SECRET_KEY`: 48+ random characters, e.g. `python3 -c "import secrets;print(secrets.token_urlsafe(48))"`
   - `SQP_ENCRYPTION_KEY`: another 48+ random characters, different from the first
   - `ANTHROPIC_API_KEY`: leave empty until you start real-inference testing
2. **Optionally set `SQP_SETUP_TOKEN`** on `web` (24+ random characters). If you leave it empty, the
   `web` deploy log prints a one-time setup token at each start (`First-run setup is pending. One-time
   setup token …`).
3. **Redeploy** `web` and `worker` (Railway offers to deploy the staged variable changes). Wait for
   `web` to be healthy: `/api/health` checks database reachability.
4. **Claim the workspace** at the domain with the setup token, then create the administrator. Setup is
   refused permanently once a workspace exists, and it *always* needs a token, whatever the visitor's
   address.
5. **Add your Anthropic key** (shared `ANTHROPIC_API_KEY`) only when you are ready to test real
   inference, and redeploy both services. Then turn AI on in Settings → AI and use *Test connection*.
   Until then, no request can be sent.
6. **Back up** before and after your session, and before each deployment that changes the database (§6).

## 2a. Deployment pipeline

`main` is the only branch that deploys. Work happens on task branches; nothing on them reaches Railway
until it is merged.

1. Work on a task branch (for example `claude/<task>`) and push it. CI (`.github/workflows/ci.yml`) runs
   on every push: backend, frontend, end-to-end, image and Compose jobs.
2. Open a pull request from the task branch into `main`. CI runs again on the pull request.
3. Merge when CI is green. The push to `main` runs CI once more on the merged result.
4. Railway watches `main` on both `web` and `worker` with **Wait for CI** enabled (service → Settings →
   Source), so it builds only after every GitHub check on the `main` commit has passed. A red `main`
   commit is not deployed; the previous deployment keeps serving.
5. `web` runs migrations at start, then the health check (`/api/health`) gates the switch-over. A migration
   waits at most 5 seconds for a table in use, undoes itself and tries again for about a minute, so the
   version that is still serving is never blocked for long. If it cannot finish, nothing is changed and the
   previous deployment keeps serving.
6. `worker` waits until `web` has migrated before it takes a job (*Waiting for the database to be migrated*
   in its log). The worker of the previous release can still be running for a moment. A job that fails then
   is shown as failed and can be started again.

## 2b. Going back to an earlier release

First choose the smallest step that helps:

| Situation | Step |
|---|---|
| AI behaves badly or costs too much | Settings → AI → **Turn off all AI**. No deployment needed, and it works at once |
| The application misbehaves, the data is fine | Go back to the earlier code and **keep the database as it is** (below) |
| Data was damaged | Restore the backup taken before the deployment (§6). Everything recorded since is lost |

**Keep the database as it is.** The migrations of the answer library release (0012–0016) only add tables,
columns and allowed values. The release before them (`d6a3850`, database 0011) runs on the newer database.
Everything it knows is unchanged, and what it does not know stays stored for the way forward. Don't run
`alembic downgrade` for this: it deletes the decisions' notes, who was asked, and the stored AI results.

One stored value changes: the monthly AI limit of $0, which `d6a3850` wrote into every workspace, is removed, because
no limit has to be set any more. It stays if a change of it is on record, or if a paid connection is already in force.
Then the AI page says so, and removing it is a button. (Saving the $0 there without changing it left no record.)

The release before this one has one gap: its `migrate` command stops with *Can't locate revision* on a newer
database, so **its image does not start, and Railway's *Rollback* and *Redeploy* of that deployment fail**
(the deployment that is serving stays up). Revert the merge, and keep the two files that close the gap:

```bash
git revert -m 1 --no-commit <merge commit>
git checkout <merge commit> -- backend/sqp/cli.py backend/sqp/migrations/env.py
git commit -m "Go back to the release before the answer library; keep the newer database"
```

Push this through a pull request as usual. CI passes on it, and `web` logs *The database is at 0016, which
is newer than this version. Left as it is.* From this release on, *Rollback* works directly.

What to expect on the earlier release:

- Drafting with AI pauses. That release does not know the workspace-wide permission and sends only what was
  authorized record by record. Holds and restrictions apply as before. It doesn't know the choice to leave
  statements under NDA out either: one that was authorized on its own before that choice can be sent again.
  If that matters, choose **Turn off all AI** before going back.
- Decisions show as single suggestions. Notes and questions to colleagues are not visible, but are kept.
- A file that was left out of an import shows an unknown state, and its import doesn't show as finished.
- **Don't change AI settings there**, except to turn AI off. Any change, turning it off included, is saved
  without the workspace-wide permission and the NDA choice, so both have to be set again after going forward.
- A workspace without a monthly limit of its own shows $0 there, and sends nothing to a paid provider.
  Saving any setting there writes this $0 down. After going forward, the AI page offers to remove it.

**Forward again:** revert the revert, and deploy. Merging the branch again isn't enough: git says *Already up
to date*, because its commits are in the history already.

```bash
git revert <commit that went back>
```

Then look at Settings → AI, and save it again if AI settings were changed in between. Decisions made in between are kept, and the next *Update answer
library* brings decisions and suggestions back in step. Rehearsed in both directions: evidence X9 §5.

**Going back to the old schema** (`alembic downgrade 0011`) is needed only if the newer database has to be
abandoned without restoring a backup. Take a backup first. It removes topics with their notes, people asked
and undo information, stored AI results, the workspace-wide AI permission and its exclusions. Files left out
of an import return to the state they had. Approvals, statements, restrictions, holds, sources and the
decision on each suggestion stay.

**After the first deployment of the answer library release, check one thing.** The release before it turned a bare "No"
into a suggestion that reads like a yes: "No" to *Is customer data encrypted at rest?* became "Customer data
encrypted at rest". The new release doesn't, and replaces the open ones at the next *Update answer library*. It
does not touch what somebody accepted. This query only reads, and lists library statements that rest on nothing
but a bare "No". Each needs a person to look at it:

```sql
with bare as (
  select s.proposal_id as id
  from proposal_sources s join answer_versions a on a.id = s.answer_version_id
  group by 1
  having bool_and(btrim(coalesce(a.text, '')) ~* '^(no[.!]?)?$' and (lower(a.choice) = 'no' or btrim(a.text) ~* '^no'))
)
select distinct k.display_id, k.status, r.statement
from knowledge_items k
join knowledge_revisions r on r.id = coalesce(k.approved_revision_id, k.latest_revision_id)
where exists (select 1 from proposals p join bare using (id) where p.knowledge_item_id = k.id)
   or exists (select 1 from knowledge_sources s join bare on bare.id = s.source_id
              where s.item_id = k.id and s.source_type = 'proposal');
```

Do not point a Railway service at a task branch. If a branch must be tried on Railway before merging,
create a separate Railway environment for it rather than changing `production`.

## 3. Variables

| Variable | Service | Value | Secret? |
|---|---|---|---|
| `SQP_ENVIRONMENT` | web, worker | `demo` | no |
| `SQP_DATABASE_URL` | web, worker | `${{Postgres.DATABASE_URL}}` (a Railway reference; `postgresql://` is accepted) | yes (contains the DB password) |
| `SQP_SECRET_KEY` | shared (referenced by web, worker) | 48+ random characters: `python3 -c "import secrets;print(secrets.token_urlsafe(48))"` | yes |
| `SQP_ENCRYPTION_KEY` | shared (referenced by web, worker) | another 48+ random characters, different from the above | yes |
| `SQP_SETUP_TOKEN` | web | 24+ random characters; needed once, for first-run setup (if unset, a one-time token is printed in the `web` log) | yes |
| `SQP_BLOB_BACKEND` | web, worker | `postgres` | no |
| `SQP_COOKIE_SECURE` | web | `true` (the default; Railway serves HTTPS) | no |
| `SQP_FORWARDED_ALLOW_IPS` | web | leave unset (see §5) | no |
| `SQP_AI_SPEND_CEILING_USD` | web, worker | e.g. `10`: the monthly limit on estimated AI spending. Workspaces can set a lower one, not a higher one; `0` turns paid AI off (default 25) | no |
| `ANTHROPIC_API_KEY` | shared (referenced by web, worker) | your key, added only when you start real-inference testing | **yes** |
| `SQP_SEMANTIC_RETRIEVAL` | web, worker (set on both or neither) | `true` to rank knowledge by meaning with the local model built into the image (14 §1.1). Unset = word overlap. Adds about 200 MB of memory per service | no |
| `SQP_ALLOW_SCENARIO_RESET` | worker (or wherever you run the reset) | `true` only while you want to be able to erase and reseed | no |

Never put the key in the repository, in a destination's settings or in chat. The app stores only the
*name* of the variable (`env:ANTHROPIC_API_KEY`) and reports only whether it is set.

Leave `SQP_AI_DETERMINISTIC_PROVIDER` unset on Railway. It enables the rule-based test provider used by
CI. Set it to `true` only if you want a free dry run of the workflow before using real inference; its
drafts are not AI and say so.

## 4. Health checks and logs

- `web`: Railway uses `/api/health` (set on the service and in `.railway/railway.ts`), and the image also declares a Docker
  `HEALTHCHECK`.
- `worker`: `python -m sqp worker-health` exits 0 when a worker heartbeat is recent. Run it from a
  Railway shell if drafting seems stuck.
- Logs never contain question text, answer text or credentials. Provider errors are logged by code.

## 5. Proxy addresses and rate limiting

Railway's edge forwards requests from addresses that are not published as a fixed list. The app refuses
`SQP_FORWARDED_ALLOW_IPS=*` because trusting every forwarder would let clients spoof their address. With
the default (`127.0.0.1`), every request appears to come from the edge, so the **per-source** login
limit applies to all visitors together. The **per-account** limit and lockout still apply individually.
For a single-evaluator deployment this is acceptable. Recorded as an outstanding item in the M5 report.

## 6. Backup and restore

Everything, original files included (`SQP_BLOB_BACKEND=postgres`), is in Postgres.

- **Railway backups:** if your plan offers volume backups for the Postgres service (service → Backups),
  enable a schedule or take a manual backup before each session.
- **Portable dump** from your machine, using the Postgres service's public connection URL (Postgres →
  Connect → Public network):

  ```bash
  PG_DSN='postgresql://postgres@HOST:PORT/railway' SQP_BLOB_BACKEND=postgres ops/backup.sh ./backups
  ```

  Supply the password through `~/.pgpass` so it does not appear in your shell history.
- **Restore** into an empty database with `ops/restore.sh` (see `docs/operations/backup-restore.md`).
  Set `SQP_BLOB_PATH` to an empty scratch directory; with the Postgres backend the blob archive is
  empty.

## 7. Resetting and seeding scenarios

See `docs/evaluation/m5-acceptance-guide.md` §2. In short, run these from a Railway shell on the
`worker` service (`railway ssh --service worker`) or with `railway run` against the same variables:

```bash
SQP_ALLOW_SCENARIO_RESET=true python -m sqp scenario reset --yes-erase-everything
```

```bash
python -m sqp scenario seed-c
```

## 8. Costs you control

- Railway: the three services plus Postgres storage; see Railway's pricing for your plan.
- Anthropic: nothing until you set a key and turn AI on in Settings → AI. Set your budget in the provider's console.
  Estimates are in the acceptance guide §5.
- To stop all AI spending immediately, use Settings → AI → **Turn off all AI**, set
  `SQP_AI_SPEND_CEILING_USD=0`, or remove `ANTHROPIC_API_KEY` and redeploy.
