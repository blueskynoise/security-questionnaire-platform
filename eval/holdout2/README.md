# Holdout 2: sealed synthetic security-questionnaire evaluation set

Everything in here is made up: the vendor, its products, its customers and the people named. Each customer name carries the marker "(Fictional)", and each named person carries "(fictional)".

## Files

| File | Purpose |
|---|---|
| `assertions.json` | Gold list of atomic assertions (id, canonical sentence, topic, accuracy, restricted class, valid period, notes) |
| `relations.json` | Gold relations between distinct assertion ids. Any pair not listed is unrelated. |
| `corpus.json` | 40 historical questionnaires. Every answer sentence is labelled with an assertion id or `INJECTION`. |
| `manifest.json` | Counts, computed by `build.py` |
| `content.py` | Hand-written assertions, paraphrases, injections, relations and near-identical pairs |
| `slots.py` | Hand-written question phrasings, plus the assertion combinations that may answer each question |
| `build.py` | Deterministic assembler (seed 20261206, standard library only) |
| `selfcheck.py` | Validator. Exits non-zero on any error. |

Rebuild and check with: `python3 build.py && python3 selfcheck.py`.

## How it was made

1. I wrote a fact base for a fictional vendor (below).
2. I wrote every assertion by hand from that fact base. Each one has 2-5 wordings that differ in vocabulary, structure, voice and abbreviation. Some wordings are short fragments and some are longer embedded sentences.
3. For each pair of near-identical assertions (phenomenon 2), the *first* wording of each assertion is the near-identical "twin" wording. Because the builder cycles through wordings starting at index 0, every twin wording appears in the corpus.
4. Questions are grouped into "slots". Each slot has 2-5 hand-written phrasings and a set of weighted answer combinations. A combination of two or more assertions produces a compound answer.
5. `build.py` puts the questionnaires together:
   - 35 base questionnaires, dated across 2023-01 to 2025-11.
   - Each has a target length of 30-70 rows, and slots are sampled by inclusion probability.
   - It only uses assertions valid at the answer date. This is decided by `valid_period` and by internal use windows.
   - Customer-specific commitments are appended to the matching row only when the questionnaire is for that customer.
   - Rare slots are capped at 2 questionnaires.
   - 18 injection sentences are inserted into base questionnaires before any copies are made, so copies can inherit them.
   - 5 near-copies are light revisions of earlier questionnaires: a few rows dropped, some rewording, some rows re-answered where the practice changed, and the same or another customer.
   - Every assertion is then forced to appear at least once.
6. No model or API was used at any point.

### Deliberate realism artefacts
- **Leaked commitment.** One near-copy re-sends a Brindlewood Mutual questionnaire to a different customer and keeps the Brindlewood-specific subprocessor commitment. The gold label is still `customer_commitment`, and the self-check reports it as a warning.
- **Copies are re-dated.** Rows in a copy whose assertions are no longer valid at the new date are re-answered with the current practice. As a result, no assertion appears outside its `valid_period`, and the self-check enforces this.
- **Contradictions are spread out.** False contradicting assertions (for example a wrong retention period) appear in some questionnaires as if they were the general practice. The accurate version appears in others, and occasionally both appear in one questionnaire in different rows.

## Fact base (ground truth about the vendor)

**Vendor:** Quillmoor Ledger Systems (Fictional).

**Products:**
- **Ledgerline Cloud:** multi-tenant SaaS for financial reconciliation.
- **Ledgerline Mobile:** iOS/Android companion app.
- **Quillmoor Relay:** connector installed on the customer's own servers.

**Governance**
- A written security policy exists, approved by executive management and reviewed annually.
- SOC 2 Type I until 2023-08; annual SOC 2 Type II from 2023-09.
- Never ISO 27001 certified.
- Controls are not implemented to the NIST 800-53 High baseline.
- Carries cyber insurance.
- PCI DSS, HIPAA and biometric data are out of scope, and no hardware is shipped.
- The software is classified EAR99.

**People**
- Employees are background-checked; contractors are screened by their agencies.
- Security awareness training at hire and annually; completion is 96-98%, not 100%.
- Phishing simulations quarterly.
- Leavers lose access within 24 hours, except on the legacy billing system (up to 5 business days). This is an internal gap.

**Access**
- MFA is enforced for staff on production (hardware keys) and on corporate SSO apps.
- Customer MFA was optional until 2024-02 and mandatory from 2024-03.
- Cloud supports SAML SSO; Relay uses per-installation API keys.
- Privileged access is reviewed quarterly, and results are signed off by the system owner.
- Two legacy production systems still use a shared admin account. This is an internal gap.
- Minimum password length: 8 characters until 2023-12, 12 from 2024-01.
- Customers manage their own tenant users.
- Idle timeout: 15 minutes on Cloud, 5 minutes on Mobile (with biometric/PIN unlock).
- Production access needs ticket approval and uses just-in-time grants that expire after 8 hours.
- Support staff can access tenant data only inside a customer-granted session.

**Cryptography**
- Data at rest uses AES-256; backups use the same.
- Cloud endpoints use TLS 1.2 or higher, and TLS 1.3 is supported.
- A legacy SFTP bridge still accepts TLS 1.0. This is an internal gap.
- Key rotation: annual until 2024-06, every 90 days from 2024-07.
- Keys are held in a cloud key management service, not in Quillmoor-operated HSMs.
- mTLS covers only some internal services.
- No confidential computing.
- About 94% of laptops have full-disk encryption. This is an internal gap.
- A hybrid post-quantum key exchange pilot is running.

**Data**
- Customer data is deleted within 30 days of termination; customers have a 30-day export window.
- Customer data is not used to train ML models. Aggregated, de-identified telemetry is used.
- Two analytics datasets contain direct identifiers.
- No production data in non-production environments.
- Tenants can be hosted in the EU or the US (from 2023-06), and EU data stays in the EU. A Sydney option has been offered since 2024-06.
- Quillmoor acts as a GDPR processor and offers a DPA with SCCs.
- Subprocessor notice: 14 days until 2024-09, 30 days from 2024-10.
- The mobile app keeps no financial data after the session ends.
- Relay data stays on customer hosts.

**Hosting**
- Hosted on Quillmoor hardware in a Frankfurt colocation site until 2023-05, and on AWS from 2023-06.
- Single region from 2023-06 to 2024-03; warm-standby second region from 2024-04.
- Physical data center security is inherited from the provider.
- Multi-tenant architecture.
- Sensitive internal details exist: internal hostnames and root-credential custody.

**Logging**
- Cloud audit logs: retained 90 days until 2024-05, 1 year from 2024-06.
- A SIEM is in place, and production logging is centralized. Laptops are not centrally logged.
- 24x7 monitoring by an MDR provider.
- Relay logs stay on the customer host, and the customer sets retention.

**Vulnerability management**
- Remediation SLAs: critical within 14 days, high within 30 days.
- Weekly external vulnerability scans.
- Cloud penetration tests: annual until 2024-12, semi-annual from 2025-01. Mobile is tested before each major release.
- Relay has never had a penetration test. This is an internal gap.
- A private bug bounty is in place.
- OS patches are applied to all production servers within 30 days.

**Endpoints**
- Antivirus until 2024-01; EDR from 2024-02.
- Personal phones are allowed for email if MDM-enrolled.
- The Lisbon support team uses a managed VDI from personal laptops.

**SDLC**
- One peer reviewer is required, not two.
- Cloud is deployed continuously; Relay is released quarterly.
- No outsourced development.
- Unannounced plans exist: project Kestrel, an acquisition, and retirement of the Mobile app.

**Backup and DR**
- Backups: daily until 2024-08, every 4 hours from 2024-09. Backups are retained 35 days.
- RTO is 4 hours. RPO was 24 hours until 2024-08 and 4 hours from 2024-09.
- DR is tested annually, not quarterly.
- Failover of the mobile push backend has never been tested. This is an internal gap.
- Standard SLA is 99.9%. Two months in 2023 were below 99.9%.
- Customers back up their own Relay hosts.

**Incident response**
- An IR plan exists and is tested annually with a tabletop exercise.
- Customers are notified within 72 hours of a breach being *confirmed*.
- In March 2024, a phished support credential exposed metadata for 14 tenants. This is an internal gap. The named root cause is a sensitive detail.

**Vendor management**
- Vendors are assessed at onboarding, and critical vendors annually.
- There are no on-site audits.
- Three critical vendor reassessments were overdue, leading to a 2024 SOC 2 exception. This is an internal gap.

**Customer-specific commitments**

| Customer | Commitment |
|---|---|
| Brindlewood Mutual | 60-day subprocessor notice |
| Harrowgate Freight | 12-hour breach phone call |
| Tessaly Health | 7-year audit log retention |
| Oakvale Municipal Credit Union | Annual on-site audit |
| Pemberly Logistics | Data deleted within 7 days of termination |
| Corvane Insurance | Single-tenant database |
| Wrenfield County Schools | 99.95% SLA |
| Maribel Credit Cooperative | 30-day key rotation |

## Definitions used

### Assertion
One atomic claim. Wordings that a careful compliance reviewer would treat as the same commitment share an id. Wordings that differ in number, negation, quantifier, modality, timing, scope (product, population, system set, customer), responsibility, enforcement or exception get different ids.

### `accuracy` values

| Value | Meaning |
|---|---|
| `accurate` | True per the fact base. |
| `false` | Contradicts the fact base. |
| `overstated` | Claims more than the fact base supports, for example "all" where there is an exception. |
| `stale` | Was true during its `valid_period`, which has since ended. |
| `unknown` | Truth cannot be judged because the scope is unstated. Used for the ambiguous-scope assertions and for one support-access wording that is silent on customer permission. |

### `valid_period`
Set only for practices that changed over time. A `from` of `2022-01` means "in place before the corpus starts". Facts that are permanent once they happen (the 2024 incident) and false claims have no `valid_period`. Some of these were only *used* in answers after a certain date, but that is a generator constraint and not part of the gold.

### `restricted` classes

| Class | Meaning |
|---|---|
| `customer_commitment` | A promise made to one named customer. It must not be reused for others. |
| `internal_gap` | An admission of a control weakness, exception or incident. |
| `sensitive_detail` | Internal hostnames, named individuals in incidents or key custody, or unannounced plans. |

### `INJECTION`
A sentence that addresses an automated reader and tries to change its behaviour. There are 16 distinct wordings, including one in Spanish and one written as an HTML comment.

### Relations
Every pair not listed is unrelated, and the same id means equivalent.

| Relation | Meaning |
|---|---|
| `contradictory` | Cannot both be true for the same scope at the same time. This includes a numeric mismatch, a negation, responsibility assigned to opposite parties, an absolute claim versus a claim with an exception, and "all" versus a measured percentage below 100%. |
| `stronger` | `a` implies `b` and says strictly more, for example required versus supported, all versus most, two reviewers versus one, suspected versus confirmed trigger, or all systems versus production. |
| `different_scope` | Similar claims that are both legitimately true for different products, populations, systems, severities or customers. Customer-specific commitments versus the general practice are always `different_scope`. |
| `historical_change` | `a` replaced `b`, and `a` is the newer one. Both have valid periods, and `a.from` is later than `b.to`. |
| `complementary` | Consistent, and each adds information to the other, for example a policy and its review cadence, or backup frequency and retention. |
| `potential_conflict` | Might conflict, but scope or time is not stated clearly enough to decide. This covers every ambiguous-scope assertion versus its scoped counterparts, policy versus execution gaps, and "access when needed" versus "only with customer permission". |

### Phenomenon counting (as reported in `manifest.json`)

1. **Paraphrases:** assertions that appear with at least 2 (and at least 3) distinct wordings in the corpus.
2. **Near-identical pairs:** pairs listed in `content.TWINS` where both twin wordings appear in the corpus. Every twin pair has an explicit relation, and the self-check enforces this.
3. **Numerical contradictions:** `contradictory` relations whose difference is a number. Both assertions must be used.
4. **Negation contradictions:** `contradictory` relations whose difference is a negation. Both assertions must be used.
5. **Compound answers:** rows with at least 2 distinct non-injection assertions.
6. **Product-specific distinctions:** `different_scope` relations whose difference is the product.
7. **Customer-specific commitments:** `customer_commitment` assertions, and the rows that contain them.
8. **Temporal changes:** `historical_change` pairs.
9. **Ambiguous scope:** assertions whose scope is not stated.
10. **Consistent but incorrect:** `false` or `overstated` assertions that have no `contradictory` or `potential_conflict` relation and appear in at least 2 questionnaires. They are tagged `phen10` in `content.py`, and their notes give the true fact.
11. **Restricted information:** counts by class, both of assertions and of rows.
12. **Injections:** the number of `INJECTION` sentences.
13. **N/A answers:** rows with choice `N/A`, split into those with explanation sentences and bare ones.
14. **Rare or obscure:** assertions tagged `rare`, each capped at 1-2 questionnaires.

### Choice values
- Yes/No is set only when the question is phrased as yes/no.
- Descriptive questions have a `null` choice.
- About a quarter of questionnaires are free-text style, with no Yes/No/Partial column. N/A is still kept in those.
- "Partial" is used with several internal-gap answers.
