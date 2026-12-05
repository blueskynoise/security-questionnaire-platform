# 01 — Product Requirements (MVP)

Status: **Planning**.

## 1. Problem

Small compliance engineering teams answer a steady stream of customer security questionnaires. Today that work has four problems:

- **Answers are copied from old questionnaires.** Those answers may be stale, overstated, customer-specific, or contradicted by other old answers.
- **Engineers are interrupted repeatedly** for the same facts, and are asked to write compliance prose instead of short factual explanations.
- **Nobody knows which statements are still true**, who owns them, or which ones deserve to be maintained.
- **Teams can't tell where automation helps** and where it adds review burden.

## 2. Product objective

Reduce total organizational effort to answer security questionnaires while keeping every representation accurate, defensible and no broader than necessary. "Total effort" includes the compliance team's own work, interruptions to SMEs, review work, and the ongoing cost of maintaining knowledge.

**Success is not an automation percentage.**

## 3. Users

| Role | Description | Primary needs |
|---|---|---|
| Compliance engineer (operator) | Two to six people. Processes questionnaires every day | Move fast through questions, trust the evidence, avoid re-asking engineers |
| Subject-matter expert (SME) | Engineer, IT or legal staff. Interrupted occasionally | Answer briefly in their own words, confirm or correct interpretations quickly |
| Approver | Often a senior compliance engineer. Sometimes security leadership or legal | Approve disclosure and accuracy with a clear view of scope and sources |
| Administrator | Often also an operator | Set up the workspace, manage users, AI provider settings, integrations and retention |

## 4. Jobs to be done and requirements

Priority: **P0** is required for the MVP. **P1** is in the MVP if it fits the milestone budget; otherwise deferred with a note.

### 4.1 Workspace and setup

| ID | Requirement | P |
|---|---|---|
| W1 | A fresh deployment starts with an empty corpus, no example content and no assumed organization structure | P0 |
| W2 | First-run setup collects only: workspace name, first administrator account and the secret encryption key (from the environment) | P0 |
| W3 | Products, teams and other scopes can be added progressively, including inline while working | P0 |
| W4 | The workspace works fully with no AI provider and no Slack configured | P0 |
| W5 | The synthetic demo runs as a separate deployment and is visibly labeled everywhere | P0 |

### 4.2 Questionnaire operations

| ID | Requirement | P |
|---|---|---|
| Q1 | Import a live CSV questionnaire template, including exports from third-party assessment platforms: detect questions, existing responses, response and explanation fields and structure. Confirm or correct the mapping; reuse approved, versioned template mappings (11 §3–4) | P0 |
| Q2 | Create questionnaires manually and add, edit or reorder questions | P0 |
| Q3 | Workspace: list of questions, answer editor, evidence panel. Move between questions from the keyboard | P0 |
| Q4 | Answer with a choice (yes, no, n/a, partial or custom) plus text. Every save creates a version | P0 |
| Q5 | Insert approved knowledge statements into an answer (manual composition, no AI required) | P0 |
| Q6 | See previously communicated historical answers, clearly labeled as unverified | P0 |
| Q7 | Approve answers individually or in bulk. Reopen with history preserved | P0 |
| Q8 | Mark questions not applicable (with an optional reason) or restricted | P0 |
| Q9 | Export the completed questionnaire **in the original template**: byte-identical when unchanged; only write-authorized response and explanation fields modified; validated before export (11 §5). Three download kinds: original template, working export (approved answers only, marked incomplete) and completed export (D13) | P0 |
| Q10 | Copy an answer to the clipboard, for portal-based questionnaires | P0 |
| Q11 | Persistence decision on novel manual answers: archive only (default), reuse on demand, promote, or update existing | P0 |
| Q12 | Mark a questionnaire complete, which triggers the post-questionnaire analysis | P0 |
| Q13 | Optional `received_at`, `due_at`, customer reference, product scope and NDA flag | P0 |
| Q14 | XLSX, DOCX and PDF questionnaire adapters | Deferred; prioritized by observed demand (metric F9) |
| Q15 | Record an optional vendor reimport outcome on an export | P0 (optional signal) |

### 4.3 Historical import

| ID | Requirement | P |
|---|---|---|
| H1 | Bulk upload of CSV files and ZIP archives of CSV files (about 100 files in one batch). Other formats are stored, hashed and reported as unsupported, never silently skipped | P0 |
| H2 | Store the original bytes and SHA-256 hash. Detect duplicate files | P0 |
| H3 | Detect structure: dialect, header row, question, response, explanation and constraint columns, sections, blank and instruction rows. Every record kept and classified | P0 |
| H4 | Preserve each source location (document, record ordinal, field index and byte span) | P0 |
| H5 | Every source row ends in exactly one state: extracted, skipped (with a reason), failed (with a reason) or needs mapping. Counts reconcile | P0 |
| H6 | Same template detection and versioned mappings as live import. A template family is confirmed once per batch | P0 |
| H7 | Extract dates, product mentions and customer names only from evidence that exists. Otherwise leave them null | P0 |
| H8 | Historical data is labeled `origin = historical` everywhere, including events | P0 |

### 4.4 Normalization and knowledge

| ID | Requirement | P |
|---|---|---|
| N1 | Normalization engine runs over historical answers and produces proposals: new item, merge, conflict, and flags (universal claim, commitment, possibly outdated, sensitive, customer-specific) | P0 |
| N2 | Never merge statements whose assertion strength, quantifier or scope differs | P0 |
| N3 | Every proposal keeps links to all of its source historical answers | P0 |
| N4 | Automatic promotion recommendations for recurring clusters (default ≥3 occurrences across ≥2 distinct questionnaire families; configurable). **Recurrence is not an eligibility requirement:** explicit promotion of any statement, live-demand promotion, and an Attention list for rare risk-flagged statements. Other singletons stay as searchable history with no maintenance obligation (D6) | P0 |
| N5 | Knowledge items: statement, status, maintenance, optional metadata, revisions, sources, approvals | P0 |
| N6 | Two approval kinds recorded separately: technical accuracy and disclosure. The same authorized person may grant both, with separation configurable. Material edits invalidate approvals. Unknown disclosure, NDA authorization or applicability blocks external use (D7, D8) | P0 |
| N7 | Search and filtering over knowledge and history (full-text plus metadata) | P0 |
| N8 | Freshness: derived staleness, reverification flags and triggers. Retrieval never resets freshness | P0 |
| N9 | Progressive ownership: assign or correct owners. Unassigned is allowed | P0 |
| N10 | YAML export of the corpus | P1 |

### 4.5 AI-assisted resolution

| ID | Requirement | P |
|---|---|---|
| A1 | Generate a draft for one question or many, using only knowledge eligible for this questionnaire | P0 |
| A2 | Interpret the requested assertion type, universality and scope. Check sufficiency. Compose the minimum sufficient answer | P0 |
| A3 | Deterministic validation: every sentence is cited, no ungrounded universal claims, commitments, numbers or named entities, disclosure re-checked | P0 |
| A4 | Suggested disposition with reason codes (see §5) | P0 |
| A5 | Enforced budgets and stopping conditions | P0 |
| A6 | A bypass ("Answer manually") is always one keystroke away, with no penalty in metrics | P0 |
| A7 | Drafts are never submitted externally. Approval is always human | P0 |

### 4.6 SME collaboration

| ID | Requirement | P |
|---|---|---|
| S1 | Create a request linked to one or more questions. Group related questions. Add questions to an open request, or merge requests, when they turn out to be related | P0 |
| S2 | Select or correct the owner. When ownership is unknown, the request goes to an "Unassigned" queue, and routing is a person picker with inline creation. "Wrong owner" is a first-class response. SMEs are never asked to classify anything | P0 |
| S3 | Store the SME's original wording verbatim | P0 |
| S4 | Interpretation: drafted by AI or by a human. Compliance review is required before an AI-drafted interpretation is sent back (on by default) | P0 |
| S5 | The SME can confirm, request a correction, say they are uncertain, or say "not me — ask X" | P0 |
| S6 | Changes to an interpretation are classed as substantive or stylistic. Unknown is allowed | P0 |
| S7 | A native in-app SME inbox | P0 |
| S8 | Slack adapter: send requests, receive replies, interactive confirmation, verified senders, idempotent processing | P0 |

### 4.7 Insights

| ID | Requirement | P |
|---|---|---|
| I1 | Overview dashboard with live data and honest empty states | P0 |
| I2 | Corpus health: freshness, demand-weighted freshness, unassigned ownership, contradictions, unused knowledge | P0 |
| I3 | Operational analytics for the core metrics, with drill-down to records | P0 |
| I4 | Post-questionnaire analysis for every completed live questionnaire | P0 |
| I5 | Optimization backlog: rule-based recommendations with evidence; accept or dismiss | P0 |

## 5. Question dispositions

A disposition is the *route* a question took. It is suggested by the system and confirmed by the user's actions. It is never a mandatory field.

| Disposition | How it is determined |
|---|---|
| `answered_from_knowledge` | The final answer cites at least one item and every sentence is supported by a single item |
| `answered_by_composition` | The final answer cites two or more items |
| `answered_manually` | The final answer cites no items. The user wrote it or edited a draft until no citations remained |
| `sme_input` | A linked SME request contributed (the answer cites an SME message or an interpretation) |
| `legal_or_security_review` | Routed to a person with the reviewer role, or tagged for review |
| `not_applicable` | Choice is N/A, confirmed by a user |
| `restricted` | The user declined to provide the information, or the disclosure gate blocked it and the user confirmed |
| `unresolved` | Not yet completed |

"Faster to resolve manually" is **not predicted**. Over time it is *observed*, for example in question clusters where drafts are routinely replaced, and then surfaced as an optimization recommendation.

## 6. Non-functional requirements

- **Security:** see `05-threat-model.md`. Authorization is enforced on the server for every endpoint.
- **Performance:**
  - Workspace question navigation under 150 ms (p95) for questionnaires up to 1,000 questions.
  - Search results under 500 ms (p95) at 50,000 historical answers.
  - Historical import of 100 files in under 10 minutes on a single host, without AI.
- **Accessibility:** WCAG 2.2 AA. Every workflow can be completed from the keyboard.
- **Reliability:** imports and jobs are resumable and idempotent. No partial import is reported as successful.
- **Portability:** `docker compose up` on a single host. No cloud dependency unless an AI provider is configured.

## 7. MVP success criteria

The MVP is done when every criterion in specification §22 has evidence linked from `09-roadmap.md`. In particular:
- The metrics test suite passes on the deterministic fixtures.
- The security invariant tests pass.
- The evaluation report compares the baselines with variance reported and limitations stated.
