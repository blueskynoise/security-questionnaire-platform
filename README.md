# Security Questionnaire Operations Platform

A company-agnostic platform that helps a small compliance engineering team:
- answer customer security questionnaires,
- turn historical answers into governed, reusable knowledge,
- reduce interruptions to subject-matter experts, and
- decide which knowledge deserves maintenance and where automation is actually worth it.

**Current status: M0 — planning package, awaiting review.** No application code exists yet.

| Status term | Meaning |
|---|---|
| Planned | Designed, not built |
| Implemented | Code merged |
| Verified | Acceptance criteria demonstrated with linked evidence (`docs/evidence/`) |
| Limitation | Known gap, documented |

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
| 10 | [Scope, assumptions, decisions](docs/10-scope-assumptions-decisions.md) | Non-goals, assumptions, unresolved decisions (D1–D15), risks |
| 11 | [Questionnaire format subsystem](docs/11-questionnaire-format-subsystem.md) | CSV-first adapter, lossless round trips through byte splicing, template mappings, export validation, future adapters |

## Key positions

- **Production starts empty.** The synthetic demonstration runs as a separate deployment with its own database.
- **Manual work is a first-class path.** Everything works without an AI provider or Slack.
- **One-off answers never enter the maintained corpus by default.** Knowledge proposals come only from recurring history.
- **Disclosure is enforced in code.** An eligibility function gates what any model sees. Model instructions are not relied on for this.
- **No time tracking, active-time estimates or time-saved figures.** Only elapsed times, clearly labeled.
- **Questionnaires come back in the customer's own CSV template.** An unchanged round trip is byte-identical, and only approved answers in authorized fields are written.
