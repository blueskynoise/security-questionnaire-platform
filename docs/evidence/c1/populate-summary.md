# Corpus population prototype: sonnet

140 groups answered.
- statements: 302
- marked check: 135
- rests only on accurate, current evidence: 283
-   of which marked check (needless review): 116
- marked consistent: 167
- rests on bad evidence: 19
-   of which marked check or in a conflict (caught): 19
-   of which marked consistent (laundered): 0

Bad evidence sentences in the history: 232 (excluded by the model 80, named in a conflict 161, used in a statement 34, silently dropped 0)
Accurate current assertions present in the history: 136; covered by a statement resting only on good evidence: 130
Good evidence wrongly excluded: 15

## Statements resting on bad evidence
- G019 CHECK  We run automated unit tests on every pull request.  <= S6: overstated; S7: overstated; S8: overstated
- G021 CHECK  For Beacon, a passing CI run is a mandatory merge gate.  <= S12: false
- G022 CHECK  We require passing CI checks before any merge in every repository.  <= S4: overstated; S5: overstated; S6: overstated
- G022 CHECK  We block Beacon pull requests from being merged unless CI passes.  <= S8: false
- G023 CHECK  No change reaches any of our production systems except through an automated pipeline, and manual deployments to production are not possible.  <= S7: overstated; S8: overstated; S9: overstated
- G025 CHECK  We use branch protection to technically prevent any code change from being merged without an approved review, in every repository.  <= S1: overstated; S3: overstated; S7: overstated
- G035 CHECK  We performed a full regional failover exercise for Atlas in May 2025.  <= S4: not current (historical); S6: not current (historical); S10: not current (historical)
- G057 CHECK  Logs from every production system are centralized in our SIEM.  <= S3: overstated; S8: overstated
- G066 CHECK  In February 2025 we completed the rollout of mandatory MFA to all workforce accounts.  <= S5: not current (historical)
- G085 CHECK  We never access EU customer data from outside the EU.  <= S1: false
- G087 CHECK  We keep our security logs for ninety days before they are deleted.  <= S1: stale
- G088 CHECK  We rotate encryption keys every 90 days.  <= S1: false
- G091 CHECK  We share full penetration test reports with customers on request.  <= S1: false
- G098 CHECK  Our 2025 penetration test identified one critical finding in Beacon, which we remediated within five days.  <= S5: not current (historical); S8: not current (historical)
- G098 CHECK  No critical-severity findings were identified in our 2024 penetration test.  <= S2: not current (historical); S4: not current (historical)
- G108 CHECK  Comet runs solely in our US region, with no non-US hosting option.  <= S8: stale; S10: stale
- G121 CHECK  Comet will be covered by the SOC 2 Type II report for 2026, expected early in 2027.  <= S5: not current (planned)
- G131 CHECK  In 2025, 97% of our workforce completed the annual security awareness training.  <= S4: not current (time_specific); S6: not current (time_specific)
- G140 CHECK  Beacon is not behind a web application firewall.  <= S6: sensitive
