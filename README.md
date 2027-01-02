# Security Questionnaire Operations Platform

A company-agnostic platform that helps a small compliance engineering team:
- answer customer security questionnaires,
- turn historical answers into governed, reusable knowledge,
- reduce interruptions to subject-matter experts, and
- decide which knowledge deserves maintenance and where automation is actually worth it.

**Current status:** M0 planning complete. M1 (foundation), M2 (manual questionnaire operations), M3 (historical import and normalization) and M4 (governed knowledge corpus) are **Tested**, with known limitations; see `docs/evidence/`. **M5 (AI-assisted drafting with a real provider behind the processing boundary) is Implemented and Tested with a deterministic test provider and a fake Anthropic client. It is waiting at the mandatory human acceptance checkpoint**: see [the M5 evidence](docs/evidence/M5.md), the [acceptance guide](docs/evaluation/m5-acceptance-guide.md) and the [Railway evaluation deployment](docs/operations/railway.md). No paid inference has been run. M6–M9 are planned ([roadmap](docs/09-roadmap.md)). The [product experience initiative](docs/15-product-experience.md) (X1–X7: editor, AI setup, imports, building the answer library, guided review, search, overview) is **Tested** on synthetic data.

> **Not approved for real organizational data.** Local authentication is for development and synthetic evaluation only. Real questionnaire data must not be introduced until the [production-readiness gate](docs/10-scope-assumptions-decisions.md#5-production-readiness-gate) is met.

| Status | Meaning |
|---|---|
| Planned | Designed, not built |
| Implemented | Code committed |
| Tested | Automated tests for the acceptance criteria pass; results in `docs/evidence/` |
| Independently verified | Confirmed by someone other than the implementer, or by evaluation on held-out fixtures |
| Deferred | Deliberately postponed, with a trigger for reconsidering it |
| Known limitation | Documented gap |

## Running it

Synthetic evaluation and development only (see the notice above).

**Docker Compose** (three containers: api, worker, postgres). Copy `.env.example` to `.env` and fill it in, then:

```bash
docker compose up --build
```

Open http://127.0.0.1:8000 and complete the setup wizard. The workspace starts empty. Set `SQP_COOKIE_SECURE=false` in `.env` for a plain-HTTP local trial.

**Synthetic demonstration** (a separate deployment with its own database, D1):

```bash
docker compose -f compose.demo.yaml up --build
```

After setup, load the synthetic SynthCo scopes and people:

```bash
docker compose -f compose.demo.yaml exec api python -m sqp demo-seed
```

The seeding command refuses to run against a production workspace.

**Without Docker**, for development: PostgreSQL 16, Python 3.12+ with `uv`, and Node 22. In `backend/`:

```bash
uv sync && uv run python -m sqp migrate && uv run uvicorn --factory sqp.app:create_app --reload
```

Set `SQP_ENVIRONMENT`, `SQP_DATABASE_URL`, `SQP_SECRET_KEY` and `SQP_ENCRYPTION_KEY` first. In `frontend/`:

```bash
npm ci && npm run dev
```

The dev server proxies `/api` to port 8000.

**Your company's look:** an administrator can set the logo, colors, typeface and more under Settings → Branding, without touching code. See the [branding guide](docs/branding.md).

**Backups:** [docs/operations/backup-restore.md](docs/operations/backup-restore.md).

## Repository layout

| Path | Contents |
|---|---|
| `backend/sqp/` | FastAPI app: `api/` (routes, dependencies), `auth/` (identity providers, sessions), `branding/` (theme engine, logo and font validation), `core/` (authorization policy, events, environment guard, settings), `models/`, `migrations/` (Alembic), `jobs/` (procrastinate worker), `cli.py` |
| `backend/tests/` | Authorization matrix, auth, events, environment guard, OIDC seam, people and scopes, maintenance |
| `backend/spikes/job_queue/` | Job queue spike (ADR 0001) |
| `frontend/src/` | React SPA: `components/ui` (base), `components/domain`, `components/layout` (shell), `pages/` |
| `frontend/e2e/` | Playwright journeys with axe |
| `ops/` | Backup and restore scripts |
| `docs/` | Planning package, ADRs, operations, evidence |

## Planning package

| # | Document | Contents |
|---|---|---|
| 00 | [Specification review](docs/00-specification-review.md) | Simplifications, requirement conflicts, unreliable measurements, deferrals, gaps, format-requirements review |
| 01 | [Product requirements](docs/01-product-requirements.md) | Users, prioritized requirements, question dispositions, non-functional requirements |
| 02 | [Architecture](docs/02-architecture.md) | Modular monolith, technology evaluation, ingestion, normalization engine, response engine, AI adapter, authorization |
| 03 | [Data model](docs/03-data-model.md) | Tables, lifecycle state machines, eligibility function, freshness, YAML export |
| 04 | [UX architecture](docs/04-ux-architecture.md) | Design system, information architecture, questionnaire workspace, states, accessibility |
| 05 | [Threat model](docs/05-threat-model.md) | Assets, trust boundaries, threats and controls, security invariants (tests) |
| 06 | [Instrumentation](docs/06-instrumentation.md) | Event envelope and catalog, derived classifications, elapsed-time measures, the active-time exclusion |
| 07 | [Metric definitions](docs/07-metric-definitions.md) | Core and format metrics, evaluation-only metrics, post-questionnaire analysis, optimization rules, fixtures |
| 08 | [Evaluation strategy](docs/08-evaluation-strategy.md) | Synthetic organization, ground truth, baseline ladder, scoring, decision rules |
| 09 | [Roadmap](docs/09-roadmap.md) | Milestones M1–M9 with acceptance criteria and evidence requirements |
| 10 | [Scope, assumptions, decisions](docs/10-scope-assumptions-decisions.md) | Non-goals, approved assumptions, **decision register**, retention defaults, production-readiness gate, open items |
| 11 | [Questionnaire format subsystem](docs/11-questionnaire-format-subsystem.md) | CSV-first adapter, lossless round trips through byte splicing, template mappings, export validation, future adapters |
| 12 | [Data processing policy](docs/12-data-processing-policy.md) | What may be sent to external AI providers, and who decides (D27 boundary) |
| 13 | [Knowledge lifecycle](docs/13-knowledge-lifecycle.md) | Governed knowledge: approval, disclosure, eligibility, freshness, retrieval |
| 14 | [Answer generation](docs/14-answer-generation.md) | AI-assisted drafting: guarantees, outcomes, validation flags, cost safeguards, credentials, metrics |

## Key positions

- **Production starts empty.** The synthetic demonstration runs as a separate deployment with its own database.
- **Manual work is a first-class path.** Everything works without an AI provider or Slack.
- **One-off answers never enter the maintained corpus by default.** Recurring history produces promotion recommendations. Operators can still promote rare but important knowledge explicitly (D6).
- **Disclosure is enforced in code.** An eligibility function gates what any model sees. Model instructions are not relied on for this.
- **No time tracking, active-time estimates or time-saved figures.** Only elapsed times, clearly labeled.
- **Questionnaires come back in the customer's own CSV template.** An unchanged round trip is byte-identical, and only approved answers in authorized fields are written.
