# 07 — Metric Definitions

Status: **Planning**. The analytics subsystem is pure Python over events and state snapshots, and is tested with deterministic fixtures (§6).

## 1. Common rules (apply to every metric unless overridden)

- **Population:** `origin = live` only. Historical import activity is reported separately, in import reports.
- **Window:** a selectable trailing window (30, 90 or 180 days), or a single questionnaire. Membership is decided by the *anchor event's* `recorded_at`. Each metric names its anchor event.
- **Deduplication:**
  - Events are deduplicated by `idempotency_key` at write time.
  - Rates count **entities**, not events. A question is counted once, in its latest state within the window.
  - Regenerated drafts don't create new questions.
- **Reopened work:** a reopened question counts by its *final* approval within the window. Reopen counts are reported as their own metric.
- **Missing data:** a metric with an empty denominator or an unavailable source is **null with `unavailable_reason`**, never 0. The UI shows "—" and the reason.
- **Evidence level** (06 §4): each metric is **observed** (exact counts and durations of recorded facts), **inferred** (a rule- or model-derived interpretation, including proxies for unobservable quantities) or **validated** (confirmed by a person or by evaluation ground truth). The labels used below map as follows: `deterministic` = observed; `proxy` = inferred; `optional-signal` = validated, but only for the subset where a person volunteered input, and always shown with coverage.
- **No mandatory classification:** no metric requires anyone to classify, time or report anything. Unknown and unavailable are acceptable results, shown as "—" with a reason, never as 0.
- **Expired detail:** after detailed-event retention (D11), stored snapshots remain but are marked non-recomputable and non-drillable.
- **Display:** the value, *n* (denominator) and the window are always shown. Medians and p90 for durations. Drill-down lists the contributing records.
- **Versioning:** a definition change bumps `metric_version`, and snapshots from different versions are not plotted on one line.

## 2. Core metrics (MVP)

Template: **ID · Name** — Purpose | Calculation | Inclusion/exclusion | Reliability | Missing data.

### Questionnaire operations

**Q1 · Questions completed** — Throughput. | Count of distinct questions whose latest `answer.approved`, `question.marked_na` or `question.marked_restricted` event falls in the window and which is not currently reopened. | Excludes deleted questions. | deterministic | 0 is a valid value when questionnaires exist; null when no live questionnaires exist.

**Q2 · AI draft coverage** — How often automation produced a usable draft. | Numerator: completed questions (Q1 set) that had at least one `generation.completed` without a hard failure. Denominator: the Q1 set *for which generation was requested*. A second figure, *generation request rate*, uses all of Q1 as the denominator. | Questions bypassed before generation count toward the request-rate denominator only. | deterministic | null when no AI provider was configured during the window (`ai_disabled`).

**Q3 · First-pass unedited acceptance** — How often the operator approved a draft unchanged (observed). This is not, by itself, a measure of draft correctness. | Numerator: Q1 questions whose approved version *is* the first AI draft version (normalized text equal, choice equal). Denominator: Q1 questions with at least one AI draft. Reported next to **Q3b, bulk-approved share** and **Q5, post-approval reopen rate**. | — | proxy | null if the denominator is 0.

**Q4 · Resolution mix** — Where answers come from. | Distribution of final dispositions (PRD §5) across Q1. *Manual resolution rate* = `answered_manually / Q1`. | Manual resolution is **not** a failure metric and is shown without red/green coloring. | deterministic | —

**Q5 · Revisions and reopens** — Rework. | (a) Median `answer.version_created` count per completed question. (b) Reopen rate = Q1 questions with at least one `answer.reopened` after their first approval ÷ Q1. | Autosave versions are coalesced: versions by the same author within 60 s count as one. | deterministic | —

**Q6 · Questionnaire turnaround (elapsed)** — Cycle time. | For questionnaires with `questionnaire.completed` in the window: median and p90 of `completed_at − start`. `start` is `received_at` when provided, otherwise `created_at`; the basis mix is shown. | Reopened questionnaires use their first completion; re-completion is reported separately. | deterministic (elapsed; **not labor**) | null if there are no completions.

**Q7 · Customer follow-ups** — Whether answers satisfied customers. | Questions with `is_follow_up = true` added to completed questionnaires ÷ completed questionnaires. | — | optional-signal | Shown as "unavailable unless follow-ups are recorded" when no follow-up flag was ever used.

### Knowledge effectiveness

**K1 · Retrieval support rate** — Did retrieval surface what the answer relied on? | Numerator: Q1 questions with generation whose approved answer cites at least one revision that was among the `retrieval.performed` candidates. Denominator: Q1 questions with generation whose approved answer cites at least one revision. | — | proxy | null if the denominator is 0.

**K2 · Retrieval miss rate** — Retrieval failures despite sufficient existing knowledge. | Numerator: Q1 questions whose approved answer cites a revision that was **eligible at generation time** and absent from the candidates. Denominator: the K1 denominator. | — | deterministic | —

**K3 · Knowledge reuse** — Demand on the corpus. | Count of `knowledge.used` events per item in the window. Reported as a distribution, plus the share of approved items with at least one use. | — | deterministic | —

**K4 · Confirmed knowledge gaps** — Real deficiencies. | Q1 questions where generation returned `insufficient` **and** the approved answer either drew on an SME request or became a new knowledge item (persistence decision `promote` or `reuse_on_demand`). | Manual edits alone never count as gaps (§16). | deterministic | —

**K5 · Repeated information requests** — Recurrence. | Live questions clustered by the normalization clusterer (feature-constrained). Count of clusters with at least 2 live questions across at least 2 questionnaires in the window, and the share of those clusters with no eligible knowledge. | — | proxy (clustering) | —

**K6 · Corpus growth and consolidation** — Corpus size direction. | Net change in approved items. Items created by origin (proposal, answer or manual). Merges accepted. Items archived. | — | deterministic | —

**K7 · Knowledge review latency** — How long approved knowledge waits for review. | Elapsed hours from `knowledge.revision_created` to `knowledge.revision_approved` (both approvals present) for revisions approved in the window; median and p90. | Elapsed time, never effort: there is no manual time tracking. | deterministic | null if nothing was approved in the window.

**K8 · Persistence-decision mix** — How completed answers are kept. | `answer.persistence_decided` in the window, latest per answer version, by decision (`archive_only`, `reuse_on_demand`, `promote`, `update_existing`). | `archive_only` is the default and creates nothing. | deterministic | null if no answer was completed.

*Implemented in M4 (`sqp/analytics/metrics.py`): K3, K6, K7, K8 and H6, with fixtures in `tests/test_knowledge.py` (AC 15). Q4 now prefers the disposition recorded on `answer.approved`. K1, K2, K4 and K5 need generation (M5) or clustering of live questions and remain unimplemented.*

### Corpus health (state metrics at the window end; demand from the trailing 90 days)

**H1 · Freshness** — The share of approved items that are not stale (03 §4), shown separately for `maintained` and `on_demand`. | deterministic

**H2 · Demand-weighted freshness** — Σ(uses × not_stale) ÷ Σ(uses) over approved items with at least one use. | deterministic | null if there are no uses.

**H3 · Unassigned ownership among demanded items** — The share of approved items with uses ≥ 2 and `owner_id IS NULL`. Low-demand items without owners are **not** counted as a problem. | deterministic

**H4 · Open contradictions (queued)** — Open conflict proposals plus open `source_conflict` reverification flags. | deterministic

**H4b · Recorded historical contradictions (not queued)** — Conflicts detected among historical records that don't touch approved knowledge, an open proposal, a commitment flag or live demand (02 §5 step 5). Shown as context, not as a backlog. | inferred

**H5 · Unused knowledge** — Approved items with 0 uses in 180 days, broken down by maintenance. *Maintained* unused items feed the archive or downgrade recommendation. | deterministic

**H6 · Review outcomes** — The distribution of reverification resolutions (verified, revised, suspended, dismissed), and the median review latency (elapsed). | deterministic

### SME friction

**S1 · Unique SME requests and questions per request** — Count of `sme_request.created`, and the mean and distribution of linked questions per request. | deterministic

**S2 · Requests by owner** — Counts per owner, including "unassigned". | deterministic

**S3 · Duplicate requests** — Requests whose linked questions fall in a K5 cluster that already had a closed SME request within 180 days. | proxy

**S4 · Initial response latency (elapsed)** — Median and p90 of `sme_request.sent` → first addressee message. | Only requests answered in the app or through the adapter; the share closed without an in-app response is shown. | deterministic (elapsed; **not labor**)

**S5 · First-pass interpretation acceptance** — Interpretations confirmed by the SME on their first sent version ÷ requests whose first interpretation was sent. | deterministic

**S6 · Substantive rejection rate** — `correction_requested` responses classified `substantive` ÷ interpretations sent. Shown with the `unknown` share. Stylistic changes are reported separately. | proxy (auto-classified, overridable)

**S7 · Approval iterations** — Median number of interpretation versions sent per closed request. | deterministic

**S8 · Owner re-routing rate** — Requests with `rerouted` or `wrong_owner` ÷ requests sent. | deterministic

### Formats (reported **split by origin**: live vs historical import; never mixed into questionnaire-operations metrics)

**F1 · Import attempts and outcomes** — Count of uploaded documents by adapter and outcome (`parsed`, `duplicate`, `failed`, `unsupported_format`, `awaiting_mapping`). | Anchor: `document.uploaded`. | deterministic

**F2 · Template recognition rate** — Parsed documents whose fingerprint matched an approved mapping ÷ parsed documents. | deterministic | null if there are no parsed documents.

**F3 · Template reuse** — Per template: number of imports reusing an approved mapping, and mapping versions created. | deterministic

**F4 · Manual mapping required** — Parsed documents that needed operator confirmation (new template or revalidation) ÷ parsed documents, split by reason (`new_template`, `material_change`, `low_confidence`). Also the share of proposed roles the operator corrected. | deterministic

**F5 · Extraction failures and unsupported structures** — Records with `failed` status, plus documents failed, by reason code; `unknown` records per document. | deterministic

**F6 · Export validation failures** — Working and completed export attempts with at least one blocking issue ÷ export attempts, by kind, and the distribution by check (V1–V12). V5 and V9–V11 failures should be 0; any non-zero value is treated as a defect. | deterministic

**F7 · Import and export processing duration (system)** — Median and p90 of server processing time (06 §5). | deterministic (system time, not human time)

**F8 · Vendor reimport outcomes (validated, optional)** — Distribution of recorded outcomes per template or platform label. | optional-signal, with coverage (outcomes recorded ÷ completed exports). Never a claim of vendor compatibility by itself (11 §6).

**F9 · Format demand** — Documents by detected format, including unsupported ones, by origin, over the window. This is the primary input for prioritizing the next adapter. | deterministic

### Response quality (production proxies)

**R1 · Validator flag rate** — The share of AI drafts with at least one validator flag, by flag type (uncited sentence, ungrounded universal claim, ungrounded commitment, ungrounded entity or number, disclosure). Plus **R1b, hard-failure discard rate**. | deterministic

**R2 · Reviewer-reported issues** — The distribution of optional `reason_code` values on `answer.rejected` (overstatement, unnecessary commitment, excessive disclosure, wrong applicability, insufficient, other). | optional-signal, always shown with coverage (reasons given ÷ rejections).

## 3. Evaluation-only metrics

These are computed only in the evaluation harness, against synthetic ground truth (08 §4):
- unsupported assertion rate
- overstatement rate
- unnecessary commitment rate
- excessive disclosure rate
- incorrect applicability rate
- insufficient response rate
- escalation precision and recall
- disposition accuracy
- normalization merge precision (no feature-violating merges)
- conflict recall

They are **not** shown in production dashboards. The demo deployment shows them in a clearly labeled "Evaluation results" panel.

## 4. Explicitly omitted

| Metric | Reason |
|---|---|
| Active labor time, time saved, cost saved | Not measurable without assumptions (§14). 00 S6 |
| Automation percentage as a goal | Not a success criterion (§22) |
| SME effort | Elapsed latency is not effort |
| Per-person productivity rankings | Surveillance risk; no operational decision needs it |

## 5. Post-questionnaire analysis (per completed live questionnaire)

This is a deterministic report built from the questionnaire's events. It is regenerated on reopen and complete (and versioned).

1. **Resolution mix** (Q4) for this questionnaire.
2. **Failure attribution (inferred)** for every question that didn't take the knowledge or composition route. These are rule-based inferences, labeled as such, never presented as validated findings. Where a reviewer gave an optional reason, that question's attribution is shown as validated. The first matching rule wins:
   - `disclosure_restricted`: generation was routed `disclosure_blocked` or `restricted_topic`, or the question was marked restricted.
   - `not_applicable`: marked N/A.
   - `retrieval_failure`: K2 condition (an eligible item was cited but not retrieved).
   - `stale_or_unverified`: the only relevant candidates were ineligible because they were `stale`, `needs_reverification` or `disclosure_unknown`.
   - `generation_failure`: eligible items were retrieved and cited in the final answer, but the draft was discarded, or the edit magnitude was `replaced`.
   - `knowledge_gap`: sufficiency was `insufficient` and no eligible item is cited in the final answer.
   - `ordinary_manual`: generation was bypassed or never requested, and none of the above applies.
   - `unknown`: anything else.
3. **SME involvement:** requests, questions per request, interpretation acceptance on the first pass, substantive corrections.
4. **Knowledge state encountered:** stale hits, contradictions surfaced, reverification flags opened.
5. **Persistence decisions** taken, and items promoted.
6. **Recommendations generated** from this questionnaire (rule IDs and evidence), possibly **none**. "No corpus changes recommended" is an explicit, normal outcome.

## 6. Optimization rules (initial catalog)

These are deterministic and versioned. Each recommendation stores its evidence, and a fingerprint makes re-runs idempotent. Thresholds are workspace settings. None of the rules uses labor estimates.

| Rule | Condition (trailing 90 days unless stated) | Recommendation |
|---|---|---|
| `promote_on_demand` | A K5 cluster with ≥3 live questions in ≥2 questionnaires, answered manually or by SME, with no eligible knowledge | Promote to knowledge (`on_demand`) |
| `promote_to_maintained` | An `on_demand` item with ≥6 uses, or uses in ≥4 questionnaires | Make it maintained, and assign an owner if unset |
| `downgrade_maintained` | A `maintained` item with 0 uses in 180 days | Downgrade to on_demand, or archive |
| `refresh_demanded_stale` | A stale or flagged item that was a candidate in ≥2 generations | Reconfirm with its owner (creates a reverification task) |
| `consolidate` | Two approved items co-cited in ≥3 answers, with high similarity and identical feature vectors | Consider merging |
| `fix_retrieval` | K2 misses ≥3 for the same item, or ≥5% of generations | Improve retrieval (synonyms, statement wording); investigate |
| `fix_generation` | ≥40% of drafts that cite the same item end with edit magnitude `replaced` | Review the composition prompt or the statement wording |
| `correct_representation` | A reverification resolved as `revised` after an owner correction, while older answers cite the prior revision | Review open questionnaires that cite the old revision |
| `improve_routing` | S8 re-routes ≥2 for the same topic cluster or owner | Update the owner of the relevant items or the scope |
| `improve_translation` | S6 substantive rejections ≥2 for the same owner or topic | Show more SME wording verbatim; review the interpretation prompt |
| `consider_source_automation` | An item revised ≥3 times in 180 days with ≥5 uses | Consider automating the source (**advice only, never built automatically**) |
| `no_action` | A post-questionnaire analysis with no rule triggered | Recorded explicitly as "no changes recommended" |

Recommendations never change approved knowledge themselves. Accepting one opens the relevant draft, task or reverification flag for a human to complete.

## 7. Test fixtures (deterministic)

Each fixture is a hand-built event sequence with expected metric values:

| Fixture | Exercises |
|---|---|
| `dup_events` | The same event delivered 3 times → counted once |
| `regenerated` | Three drafts for one question, the second approved → Q3 = 0 for that question, Q2 = 1 |
| `reopened` | Approve → reopen → edit → approve → Q1 counts once, Q5b counts 1 |
| `grouped_sme` | One request linked to 5 questions → S1 = 1 request, 5 questions per request |
| `incomplete` | A questionnaire never completed → excluded from Q6, partially included in Q1 |
| `historical_mixed` | Historical import events interleaved → excluded from every live metric |
| `missing_data` | No AI configured → Q2 and Q3 null with `ai_disabled`; no follow-ups → Q7 unavailable |
| `concurrent` | Two users approve versions of the same question out of order → the latest approval wins; no double count |
| `retrieval_miss` | An approved answer cites an item that was eligible but not retrieved → K2 = 1 |
| `bulk_approve` | 20 approvals with `bulk = true` → Q3b reflects them |
| `stale_reuse` | 10 retrievals of a stale item, no verification → H1 unchanged, `last_verified_at` unchanged |
| `reroute` | A `wrong_owner` response, then a new request → S8 counts 1, and S1 counts 2 requests |
| `format_mix` | 5 live CSVs (3 one template, 2 new), 40 historical CSVs, 3 XLSX and 1 PDF unsupported, 1 duplicate → F1, F2, F4 and F9 by origin match; live questionnaire metrics unaffected by the historical files |
| `template_change` | Re-import with one renamed column → F4 reason `material_change`, F3 new version |
| `export_validation` | 3 export attempts: draft answer present (V1), formula-like value (V7), clean → F6 = 2/3 with the correct check distribution |
