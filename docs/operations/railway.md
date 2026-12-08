# Evaluation deployment on Railway

This is a reproducible procedure for a **synthetic-data evaluation** deployment. Nothing here has been
provisioned by the project: you create the Railway project, pay for it, and supply the Anthropic key
yourself. Use the `demo` environment, which labels the app as holding synthetic data and enables the
scenario tools. Do not load real company questionnaires, customer information or confidential records.

## 1. Architecture

| Railway service | Source | Start command | Notes |
|---|---|---|---|
| `Postgres` | Railway PostgreSQL template | — | the only stateful service; original files live in it too (`SQP_BLOB_BACKEND=postgres`), so no volume is needed |
| `web` | this repository, `Dockerfile` | the image default: migrate, then uvicorn on `$PORT` | config file `/railway.json`: health check `/api/health`, restart on failure |
| `worker` | this repository, same `Dockerfile` | `python -m sqp check-env && python -m sqp worker` | config file `/ops/railway/worker.railway.json`; runs imports, normalization and AI drafting jobs |

Both app services use the same image, and the `web` service applies migrations at start. HTTPS comes
from Railway's edge on the generated `*.up.railway.app` domain (or your custom domain).

## 2. Your actions, in order

1. **Create a Railway project** (dashboard → New Project → Empty project).
2. **Add PostgreSQL** (New → Database → PostgreSQL). Name it `Postgres`.
3. **Add the `web` service** (New → GitHub Repo → this repository, branch `claude/epic-galileo-2iib22` or
   the branch you merge to). Railway detects `railway.json` and builds the `Dockerfile`.
4. **Add the `worker` service** from the same repository. In its Settings → Config-as-code, set the
   file path to `/ops/railway/worker.railway.json`.
5. **Set the variables** (§3) on both `web` and `worker`. You can use a shared variable group.
6. **Generate a domain** for `web` (Settings → Networking → Generate Domain). Leave `worker` private.
7. **Deploy.** Wait for `web` to report healthy. `/api/health` checks database reachability.
8. **Claim the workspace.** Open the domain. The setup page asks for the **setup token**. Enter the
   value of `SQP_SETUP_TOKEN`, then create the administrator. Afterwards you may delete
   `SQP_SETUP_TOKEN`: setup is refused permanently once a workspace exists. Setup *always* needs a
   token, whatever the visitor's address. If `SQP_SETUP_TOKEN` is not set, the `web` service generates a
   random one-time token at each start and prints it in its deploy log (`First-run setup is pending.
   One-time setup token …`), so only someone with access to your Railway logs can claim the workspace.
   Setting your own token is still recommended.
9. **Add your Anthropic key** only when you are ready to test real inference. Set
   `ANTHROPIC_API_KEY` on **both** `web` and `worker` (the worker makes the calls; the web service only
   reports "configured") and redeploy. Then follow the acceptance guide to authorize the provider and
   set a spending limit. Until then, no request can be sent.
10. **Back up** before and after your session (§6).

## 3. Variables

| Variable | Service | Value | Secret? |
|---|---|---|---|
| `SQP_ENVIRONMENT` | web, worker | `demo` | no |
| `SQP_DATABASE_URL` | web, worker | `${{Postgres.DATABASE_URL}}` (a Railway reference; `postgresql://` is accepted) | yes (contains the DB password) |
| `SQP_SECRET_KEY` | web, worker | 48+ random characters: `python3 -c "import secrets;print(secrets.token_urlsafe(48))"` | yes |
| `SQP_ENCRYPTION_KEY` | web, worker | another 48+ random characters, different from the above | yes |
| `SQP_SETUP_TOKEN` | web | 24+ random characters; needed once, for first-run setup (if unset, a one-time token is printed in the `web` log) | yes |
| `SQP_BLOB_BACKEND` | web, worker | `postgres` | no |
| `SQP_COOKIE_SECURE` | web | `true` (the default; Railway serves HTTPS) | no |
| `SQP_FORWARDED_ALLOW_IPS` | web | leave unset (see §5) | no |
| `SQP_AI_SPEND_CEILING_USD` | web, worker | e.g. `10`: a hard monthly cap no workspace setting can exceed (default 25) | no |
| `ANTHROPIC_API_KEY` | web, worker | your key, added only when you start real-inference testing | **yes** |
| `SQP_ALLOW_SCENARIO_RESET` | worker (or wherever you run the reset) | `true` only while you want to be able to erase and reseed | no |

Never put the key in the repository, in a destination's settings or in chat. The app stores only the
*name* of the variable (`env:ANTHROPIC_API_KEY`) and reports only whether it is set.

Leave `SQP_AI_DETERMINISTIC_PROVIDER` unset on Railway. It enables the rule-based test provider used by
CI. Set it to `true` only if you want a free dry run of the workflow before using real inference; its
drafts are not AI and say so.

## 4. Health checks and logs

- `web`: Railway uses `/api/health` (from `railway.json`), and the image also declares a Docker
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
- Anthropic: nothing until you set a key, authorize the provider and set a monthly limit above $0.
  Estimates are in the acceptance guide §5.
- To stop all AI spending immediately, use Settings → AI processing → **Suspend all AI processing**,
  set the monthly limit to 0, or remove `ANTHROPIC_API_KEY` and redeploy.
