"""Held-out paraphrases for every SynthCo assertion.

These sentences are NOT used for tuning. Each one expresses exactly the same
claim as the assertion it is filed under in facts.py (same subject, strength,
scope, coverage, party, polarity, numbers and timing), worded differently from
every dev phrasing.
"""

HELDOUT: dict[str, tuple[str, ...]] = {
    # --- access_control: MFA ------------------------------------------------
    "A-MFA-SUPPORTED": (
        "The service offers multi-factor authentication.",
        "MFA is a supported login option.",
    ),
    "A-MFA-ATLAS-OPTIONAL": (
        "Atlas end users can opt in to multi-factor authentication; out of the box it is not compulsory.",
        "By default, enabling MFA is left to each individual Atlas user.",
    ),
    "A-MFA-ATLAS-TENANT-REQUIRE": (
        "A tenant-wide 'require MFA' switch is available to Atlas customer administrators.",
        "Atlas lets the customer's admin make two-factor authentication compulsory for everyone in the organization's tenant.",
    ),
    "A-MFA-REQUIRED-POLICY": (
        "Multi-factor authentication is a policy requirement at SynthCo.",
        "Use of MFA is required under our written security policies.",
    ),
    "A-MFA-ENFORCED": (
        "Logins are blocked unless a second factor is presented.",
        "Two-factor authentication is technically mandatory at sign-in.",
    ),
    "A-MFA-ENFORCED-PRIV": (
        "All admin and production-access accounts are technically forced to use multi-factor authentication.",
        "For privileged access, a second authentication factor is enforced by our systems.",
    ),
    "A-MFA-ENFORCED-ALL": (
        "Multi-factor authentication is enforced for 100% of user accounts.",
        "No user anywhere can log in without MFA; it is enforced universally.",
    ),
    "A-MFA-ENFORCED-WORKFORCE": (
        "Our IdP enforces multi-factor authentication on every employee and contractor account.",
        "Workforce sign-ins, for employees and contractors alike, cannot complete without MFA.",
    ),
    "A-MFA-WF-REQUIRED-POLICY": (
        "SynthCo policy states that every employee and contractor must use multi-factor authentication.",
        "Under our policies, MFA is mandatory for the entire workforce.",
    ),
    "A-MFA-WF-OPTIONAL-STALE": (
        "For employees, turning on MFA is currently voluntary.",
        "Multi-factor authentication is offered to staff, but they are not obliged to use it at the moment.",
    ),
    "A-MFA-WF-ROLLOUT-2025": (
        "Enforcement of MFA across all employee and contractor accounts was completed in February 2025.",
        "We rolled out mandatory two-factor authentication to the whole workforce, finishing in February 2025.",
    ),
    "A-MFA-BEACON-ADMIN": (
        "Every Beacon account holding the administrator role is required to use multi-factor authentication.",
        "Beacon technically requires 2FA for anyone with admin privileges.",
    ),
    "A-MFA-BEACON-STD-OPTIONAL": (
        "Beacon users who are not admins can choose whether or not to use MFA.",
        "In Beacon, two-factor authentication is not mandatory for ordinary user accounts.",
    ),
    "A-MFA-BEACON-ALL-FALSE": (
        "Every Beacon user, whatever their role, has to complete MFA to sign in.",
        "MFA is mandatory across all Beacon accounts.",
    ),
    "A-MFA-COMET-NO-NATIVE": (
        "Comet relies entirely on the customer's SAML IdP for authentication and has no MFA capability of its own.",
        "Comet does not include a native second-factor feature; sign-in goes through the customer's identity provider.",
    ),
    "A-MFA-COMET-NATIVE-FALSE": (
        "Comet includes its own MFA feature for user accounts.",
        "Two-factor authentication can be switched on inside Comet itself.",
    ),
    "A-MFA-COMET-CUSTOMER-IDP": (
        "With Comet, MFA enforcement sits with the customer and is configured in the customer's identity provider.",
        "It is up to each Comet customer to require multi-factor authentication through its own IdP.",
    ),
    "A-MFA-HW-KEYS-PRIV": (
        "Staff with privileged or production access are given company-owned FIDO2 security keys for their second factor.",
        "SynthCo provides hardware security keys to every privileged engineer.",
    ),
    "A-MFA-AUTHENTICATOR-APPS": (
        "Employees who are not in privileged roles use a phone authenticator app for MFA instead of a security key.",
        "Our non-privileged staff authenticate their second factor with TOTP or push notifications in an authenticator app.",
    ),
    "A-MFA-HW-KEYS-ALL-FALSE": (
        "Each SynthCo employee uses a physical security key as their MFA method.",
        "Hardware tokens have been distributed to all employees for two-factor authentication.",
    ),
    # --- access_control: SSO -----------------------------------------------
    "A-SSO-WF-REQUIRED": (
        "Staff are required to use our corporate identity provider's single sign-on for internal applications.",
        "SSO is mandatory for employees accessing company systems.",
    ),
    "A-SSO-WF-ALL-APPS-OVER": (
        "Without exception, every internal system authenticates via our SSO and none has local user accounts.",
        "We have no applications left with local logins; SSO covers absolutely everything.",
    ),
    "A-SSO-LEGACY-LOCAL": (
        "Our legacy billing console has not been moved to SSO and still relies on local user accounts.",
        "Local logins remain in use on the legacy billing system's administrative console.",
    ),
    "A-SSO-PRODUCT-SAML": (
        "SSO via SAML 2.0 is available in our products.",
        "Our applications can be federated with a customer IdP using SAML.",
    ),
    "A-SSO-ATLAS-BEACON-ENTERPRISE": (
        "SAML single sign-on in Atlas and Beacon is restricted to customers on the Enterprise plan.",
        "Only the Enterprise tier of Atlas and Beacon includes SAML SSO.",
    ),
    "A-SSO-CUSTOMER-CONFIG": (
        "Configuring the single sign-on connection to their IdP is the responsibility of the customer.",
        "The customer sets up and maintains its own SAML identity provider integration.",
    ),
    "A-SSO-SYNTHCO-CONFIGURES-FALSE": (
        "We take care of configuring and running the SSO integration for every customer.",
        "Responsibility for setting up each customer's identity provider connection lies with SynthCo.",
    ),
    # --- access_control: reviews, JIT, offboarding, passwords ---------------
    "A-RBAC-LEAST-PRIV": (
        "Least privilege is applied: access rights are tied to job roles.",
        "Users receive only the role-based permissions they need to do their work.",
    ),
    "A-AR-POLICY": (
        "Under our policy, user access must be reviewed periodically.",
        "A policy requirement for recurring user access reviews is in place.",
    ),
    "A-AR-PROD-QUARTERLY": (
        "Quarterly reviews are carried out for privileged and production access.",
        "Four times a year we recertify access to production and to privileged roles.",
    ),
    "A-AR-CORP-ANNUAL": (
        "Corporate applications outside production have their user access reviewed yearly.",
        "We conduct an annual access review for our non-production business systems.",
    ),
    "A-AR-ALL-QUARTERLY": (
        "Each quarter, access to all systems is reviewed for every user.",
        "Quarterly recertification covers all accounts in all applications.",
    ),
    "A-AR-ANNUAL": (
        "Access reviews take place every year.",
        "User permissions are reviewed annually.",
    ),
    "A-AR-PROD-SEMIANNUAL-STALE": (
        "Access to production is recertified on a six-monthly cycle.",
        "Reviews of production access happen every half year.",
    ),
    "A-JIT-PROD-DB": (
        "Production database access is granted on an approved, just-in-time basis and expires after at most eight hours.",
        "Approved, time-limited production database access is revoked automatically after 8 hours.",
    ),
    "A-JIT-NO-STANDING-OVER": (
        "All production access is just in time; nobody holds permanent access.",
        "Not a single engineer retains standing access to any production system.",
    ),
    "A-LEGACY-STANDING-ACCESS": (
        "On the legacy billing hosts, two engineers still hold always-on SSH access.",
        "Standing SSH access to billing-legacy remains in place for two engineers.",
    ),
    "A-OFFBOARD-24H": (
        "Terminated employees and contractors have all access removed within one day.",
        "Our HRIS-to-IdP integration deprovisions leavers within 24 hours of termination.",
    ),
    "A-OFFBOARD-IMMEDIATE-OVER": (
        "Termination triggers instant removal of all access.",
        "Departing staff lose access at the exact moment they are terminated.",
    ),
    "A-PW-MIN-14": (
        "Staff passwords under 14 characters are technically rejected.",
        "Our identity provider enforces at least fourteen characters for workforce passwords.",
    ),
    "A-PW-NO-ROTATION": (
        "Passwords don't expire periodically; they are reset only when a compromise is suspected.",
        "We have dropped scheduled password expiry and change passwords only if compromise is suspected.",
    ),
    "A-PW-ROTATION-90-FALSE": (
        "Staff must reset their passwords at 90-day intervals.",
        "Every ninety days, employee passwords expire and must be replaced.",
    ),
    "A-SHARED-PROHIBITED-BREAKGLASS": (
        "Shared logins are not permitted; the sole exception is a small set of break-glass accounts kept in our vault.",
        "Apart from vault-held emergency break-glass accounts, we prohibit shared accounts.",
    ),
    "A-SHARED-NONE-OVER": (
        "Not one shared or generic account exists in our environment.",
        "All accounts, without any exception, are individually assigned to a single person.",
    ),
    # --- sdlc: CI ----------------------------------------------------------
    "A-CI-AUTOMATED-TESTING-SDLC": (
        "Automated tests are part of how we build software.",
        "Our SDLC makes use of automated testing.",
    ),
    "A-CI-TESTS-MUST-PASS": (
        "Policy says code may not be merged until automated tests pass.",
        "A green automated test run is a policy prerequisite for merging changes.",
    ),
    "A-CI-REQUIRED-CHECKS": (
        "Pull requests can only be merged once required CI checks have passed.",
        "Required CI status checks must succeed before a merge is allowed.",
    ),
    "A-CI-ALL-REPOS-REQUIRED": (
        "Required CI checks gate merges in every one of our repositories.",
        "All SynthCo repositories enforce passing CI before anything is merged.",
    ),
    "A-CI-ATLAS-REQUIRED-CHECKS": (
        "Branch protection in the Atlas repos makes passing CI checks a requirement for merging.",
        "For Atlas code, merges are gated on required CI status checks.",
    ),
    "A-CI-COMET-REQUIRED-CHECKS": (
        "In the Comet repositories, required CI checks have to pass before merging.",
        "Comet uses branch protection so that pull requests merge only after CI succeeds.",
    ),
    "A-CI-COMET-SELFHOSTED-STALE": (
        "Comet's CI runs on self-hosted infrastructure, and its checks are not required for merging.",
        "Pull requests to Comet can be merged regardless of the self-hosted CI result.",
    ),
    "A-CI-EVERY-PR-UNIT-TESTS": (
        "Automated unit tests run for every single pull request we open.",
        "No pull request is opened without an automatic unit test run.",
    ),
    "A-CI-PR-TESTS-PRODUCTS": (
        "Each pull request to Atlas, Beacon or Comet kicks off an automated unit test run.",
        "Unit tests execute in CI on all PRs across the Atlas, Beacon and Comet repositories.",
    ),
    "A-CI-BEACON-NOT-REQUIRED": (
        "Beacon's CI tests run on pull requests but are not configured as a required check, so merges can proceed when they fail.",
        "A failing test run in Beacon's CI does not prevent the pull request from being merged.",
    ),
    "A-CI-BEACON-REQUIRED-FALSE": (
        "Beacon merges are blocked until CI is green.",
        "Passing CI is required before any Beacon pull request can be merged.",
    ),
    "A-CI-LEGACY-NONE": (
        "No CI pipeline exists for the legacy billing service.",
        "The legacy billing codebase has no automated builds or tests at all.",
    ),
    "A-CI-TOOLS-INTERNAL": (
        "Beacon is built on a self-managed Hangar CI 3.2 instance, ci-01.build.int.synthco.example.",
        "Hangar CI 3.2, which we host ourselves at ci-01.build.int.synthco.example, runs Beacon's builds.",
    ),
    # --- sdlc: review, scanning, secrets, change ---------------------------
    "A-CR-POLICY": (
        "Under the SDLC policy, every change destined for production needs a peer review.",
        "Our policy mandates peer review of all production code changes.",
    ),
    "A-CR-ENFORCED-ALL-OVER": (
        "Tooling blocks unreviewed merges in every repository we have.",
        "All repositories technically require an approved review before anything can be merged.",
    ),
    "A-CR-ATLAS-COMET-ENFORCED": (
        "Merges in Atlas and Comet are blocked without an approving review.",
        "Branch protection enforces peer review for the Atlas and Comet code.",
    ),
    "A-CR-BEACON-NOT-ENFORCED": (
        "For Beacon, code review is a policy expectation that branch protection does not enforce.",
        "Beacon's repositories don't technically block merges that lack a review.",
    ),
    "A-SAST-ATLAS-COMET": (
        "SAST is part of the CI pipelines for Atlas and Comet.",
        "Static security analysis is run on Atlas and Comet code in CI.",
    ),
    "A-SAST-ALL-OVER": (
        "Static application security testing is applied to every codebase we own.",
        "All SynthCo code goes through SAST before it is released.",
    ),
    "A-SAST-BEACON-ABSENT": (
        "Beacon has no static application security testing at present.",
        "SAST is not yet applied to the Beacon codebase.",
    ),
    "A-SCA-ALL-REPOS": (
        "All of our repositories are checked for vulnerable open-source dependencies.",
        "Software composition analysis covers every repository we host.",
    ),
    "A-SECRET-SCAN-ALL": (
        "All repositories on our code host have secret scanning turned on.",
        "Every code repository is scanned for accidentally committed secrets.",
    ),
    "A-SECRETS-VAULT": (
        "Credentials used by our applications live in a centralized vault rather than in source code.",
        "No secrets are hard-coded; they are held in a central secrets management service.",
    ),
    "A-SECRETS-VAULT-INTERNAL": (
        "Application secrets live in Keystone Vault 1.14, hosted at vault.sec.int.synthco.example.",
        "vault.sec.int.synthco.example, running Keystone Vault 1.14, is where our secrets are kept.",
    ),
    "A-SDLC-POLICY-DOC": (
        "A formal, documented SDLC policy exists and is reviewed on an annual basis.",
        "We have written down our secure development lifecycle in a policy that gets reviewed yearly.",
    ),
    "A-SECURE-CODING-TRAINING": (
        "Secure coding training is completed by all developers annually.",
        "Every year, our engineers go through secure development training.",
    ),
    "A-CHG-PIPELINE-PRODUCTS": (
        "Atlas, Beacon and Comet are deployed to production via automated pipelines.",
        "Our automated release pipelines handle all production deployments for Atlas, Beacon and Comet.",
    ),
    "A-CHG-ALL-PIPELINE-OVER": (
        "Every production deployment, on every system, goes through an automated pipeline.",
        "Nothing is ever deployed to production by hand; all changes flow through CI/CD.",
    ),
    "A-CHG-LEGACY-MANUAL": (
        "An engineer deploys the legacy billing service manually via SSH.",
        "Billing-legacy deployments are hand-run over SSH instead of through a pipeline.",
    ),
    "A-CHG-EMERGENCY": (
        "Emergency changes receive retrospective approval within two business days.",
        "Any emergency change has to be approved after the fact within 2 business days.",
    ),
    "A-ENV-SEPARATION": (
        "Our production environment lives in its own cloud account, separate from non-production.",
        "Separate cloud accounts are used for production and for development and test.",
    ),
    "A-NO-PROD-DATA-IN-TEST": (
        "Customer data from production is never used for development or testing.",
        "Non-production environments do not hold any production customer data.",
    ),
    # --- encryption --------------------------------------------------------
    "A-TLS-IN-TRANSIT": (
        "TLS is used to encrypt data in transit.",
        "Data sent over the network is encrypted with TLS.",
    ),
    "A-TLS12-MIN": (
        "Internet-facing endpoints accept only TLS 1.2 and newer.",
        "TLS versions below 1.2 are refused on all external endpoints.",
    ),
    "A-TLS10-LEGACY-STALE": (
        "TLS 1.0 and 1.1 are still accepted by the legacy v1 API.",
        "Older clients can still connect to our v1 API over TLS 1.0 or TLS 1.1.",
    ),
    "A-EAR-UNQUAL": (
        "Encryption at rest is applied to customer data.",
        "Customer data is stored in encrypted form.",
    ),
    "A-EAR-PRIMARY-AES256": (
        "We use AES-256 to encrypt customer data at rest in our primary databases and object storage.",
        "Customer data held in our main databases and object stores is encrypted at rest using AES-256.",
    ),
    "A-EAR-ALL-DATASTORES": (
        "Encryption at rest covers every system where customer data is stored, without exception.",
        "All customer data stores, including indexes and caches, are encrypted at rest.",
    ),
    "A-EAR-BEACON-INDEX-GAP": (
        "Data in Beacon's search index cluster is currently stored unencrypted at rest.",
        "The Beacon search index has not had encryption at rest turned on yet.",
    ),
    "A-EAR-SOME": (
        "Part of the infrastructure that stores customer data is encrypted at rest.",
        "Some customer datastores have encryption at rest enabled.",
    ),
    "A-EAR-BACKUPS": (
        "Backup data is encrypted.",
        "We encrypt our backups.",
    ),
    "A-KMS-MANAGED": (
        "Our encryption keys are held and managed in the cloud provider's KMS.",
        "We rely on the cloud platform's managed key management service for our encryption keys.",
    ),
    "A-KMS-ROTATION-ANNUAL": (
        "Data encryption keys rotate automatically once a year.",
        "Our KMS performs automatic key rotation every twelve months.",
    ),
    "A-KMS-ROTATION-90-FALSE": (
        "Our encryption keys are replaced every 90 days.",
        "Keys used for data encryption are rotated at ninety-day intervals.",
    ),
    "A-BYOK-ATLAS": (
        "BYOK is offered to Atlas customers on the Enterprise plan.",
        "Atlas Enterprise supports customer-managed encryption keys.",
    ),
    "A-BYOK-ALL-OVER": (
        "Customer-managed keys are available in each of our products.",
        "All SynthCo products let customers supply their own encryption keys.",
    ),
    "A-BYOK-NOT-BEACON-COMET": (
        "Customer-managed encryption keys are not supported in Beacon or in Comet.",
        "Beacon and Comet have no BYOK option.",
    ),
    "A-FDE-LAPTOPS": (
        "MDM enforces full-disk encryption across all SynthCo laptops.",
        "Disk encryption is mandatory and technically enforced on every company laptop.",
    ),
    "A-NO-BYOD-PROD": (
        "Only SynthCo-managed laptops can be used to reach production; personal devices are blocked.",
        "Access to production from personally owned devices is not allowed.",
    ),
    # --- logging -----------------------------------------------------------
    "A-LOG-RET-365": (
        "We retain security logs for a full year.",
        "Security log retention is 365 days.",
    ),
    "A-LOG-RET-HOT90-ARCHIVE": (
        "Logs remain in searchable hot storage for 90 days and are then archived, giving 365 days of retention in total.",
        "Security logs are kept hot for three months and archived until they are one year old.",
    ),
    "A-LOG-RET-90-STALE": (
        "Security log data is kept for 90 days.",
        "Our security logs have a retention period of ninety days.",
    ),
    "A-LOG-RET-7Y-FALSE": (
        "All of our logs are retained for seven years.",
        "We store all log data for 7 years.",
    ),
    "A-LOG-CENTRAL-PRODUCTS": (
        "Our SIEM centrally collects security logs from the Atlas, Beacon and Comet production environments.",
        "Production security logs for Atlas, Beacon and Comet are aggregated in a central SIEM.",
    ),
    "A-LOG-CENTRAL-ALL-OVER": (
        "Every production system feeds its logs into our central SIEM.",
        "Central log collection covers all of our production systems with no exceptions.",
    ),
    "A-LOG-LEGACY-NOT-CENTRAL": (
        "The legacy billing service's logs are not collected by our SIEM.",
        "Our SIEM receives nothing from billing-legacy; those logs remain local.",
    ),
    "A-LOG-SIEM-INTERNAL": (
        "Lighthouse SIEM 4.2 ingests logs from our log-*.prod.int.synthco.example collectors.",
        "The SIEM we use is Lighthouse 4.2, with collector hosts named log-*.prod.int.synthco.example.",
    ),
    "A-LOG-EVENTS": (
        "Our production logs record authentication events, privileged actions and configuration changes.",
        "We capture login events, admin actions and changes to configuration in production logs.",
    ),
    "A-LOG-IMMUTABLE": (
        "Security logs are written to immutable storage so they cannot be changed afterwards.",
        "Write-once storage protects our security logs from tampering.",
    ),
    "A-LOG-MON-24X7": (
        "A managed detection and response provider monitors our security alerts 24 hours a day, 7 days a week.",
        "Our alerts are watched continuously, day and night, by an external MDR service.",
    ),
    "A-LOG-MON-BH-STALE": (
        "We review alerts in business hours and escalate only critical ones to on-call outside those hours.",
        "Outside working hours, only critical security alerts are escalated; the rest wait for business-hours review.",
    ),
    "A-AUDITLOG-ATLAS": (
        "Customers have access to a year of exportable audit logs in Atlas.",
        "Atlas retains customer-visible audit logs for one year and allows them to be exported.",
    ),
    "A-AUDITLOG-BEACON-ADMIN-90": (
        "In Beacon, customers can see admin-action audit logs going back 90 days.",
        "Beacon logs only administrator actions and shows them to customers for ninety days.",
    ),
    "A-AUDITLOG-ALL-OVER": (
        "Each of our products offers customers complete audit logs.",
        "Full audit trails are available to customers across all SynthCo products.",
    ),
    "A-AUDITLOG-COMET-NONE": (
        "Comet has no audit log that customers can access.",
        "A customer-facing audit log is not available in Comet at present.",
    ),
    # --- incident_response -------------------------------------------------
    "A-IR-PLAN": (
        "Our incident response plan is documented.",
        "We have a documented plan for responding to security incidents.",
    ),
    "A-IR-PLAN-TESTED": (
        "The IR plan is tested each year with a tabletop exercise.",
        "Tabletop exercises are used annually to test our incident response plan.",
    ),
    "A-IR-TABLETOP-2025": (
        "We last tested the incident response plan with a tabletop exercise in October 2025.",
        "October 2025 is when our most recent IR tabletop exercise was held.",
    ),
    "A-IR-ONCALL-24X7": (
        "Our security on-call rotation covers incidents 24 hours a day, every day.",
        "Security incidents can be handled at any hour thanks to a 24/7 on-call rotation.",
    ),
    "A-IR-NOTIFY-GENERAL": (
        "If a security breach involves a customer's data, we notify that customer.",
        "Affected customers are notified about breaches of their data.",
    ),
    "A-IR-NOTIFY-72H": (
        "Once a personal data breach is confirmed, we notify affected customers without undue delay and in any case within 72 hours.",
        "Our DPA commits us to informing affected customers of a confirmed personal data breach without undue delay, no later than 72 hours.",
    ),
    "A-IR-NOTIFY-24H-ALL-FALSE": (
        "Any security incident is reported to all customers within 24 hours.",
        "We commit to telling every customer about any incident within a day.",
    ),
    "A-IR-NOTIFY-24H-CUSTOMER": (
        "{customer} will receive notice of any security incident within 24 hours.",
        "Our commitment to {customer} is notification of any incident within one day of discovery.",
    ),
    "A-IR-NOTIFY-48H-CUSTOMER": (
        "As set out in our contract with {customer}, a confirmed breach will be reported to them within 48 hours.",
        "{customer} has a contractual right to notification within 48 hours of a confirmed data breach.",
    ),
    "A-IR-NO-CUSTOMER-BREACH": (
        "There has never been a breach of customer data at SynthCo.",
        "So far, SynthCo has had no breaches involving customer data.",
    ),
    "A-IR-NEVER-INCIDENT-FALSE": (
        "We have a clean record with zero security incidents of any type.",
        "No security incident has ever occurred at SynthCo.",
    ),
    "A-IR-2025-STAGING-KEY": (
        "In March 2025 a Beacon staging API key leaked into a public repo; we revoked it within two hours and no customer data was affected.",
        "Our one incident was in March 2025, when a staging API key for Beacon became public in a repository; it was revoked inside two hours with no impact on customer data.",
    ),
    # --- vendor_mgmt -------------------------------------------------------
    "A-VEND-ONBOARD-REVIEW": (
        "Suppliers that will process customer data are security-reviewed before onboarding.",
        "A security assessment is a precondition for engaging any vendor that handles customer data.",
    ),
    "A-VEND-CRITICAL-ANNUAL": (
        "Our critical suppliers are re-reviewed for security annually.",
        "Each year we reassess the security of vendors we classify as critical.",
    ),
    "A-VEND-ALL-ANNUAL-OVER": (
        "All of our vendors undergo an annual security reassessment.",
        "Each vendor is security-reviewed again every year.",
    ),
    "A-VEND-NONCRIT-ONBOARD-ONLY": (
        "Vendors that are not critical get a security review at onboarding only.",
        "We review non-critical suppliers once, at onboarding, and not periodically after that.",
    ),
    "A-SUBPROC-LIST": (
        "Our list of subprocessors is published.",
        "The current set of subprocessors is publicly listed.",
    ),
    "A-SUBPROC-NOTICE-30": (
        "Customers receive 30 days' notice of any new subprocessor.",
        "Before engaging a new subprocessor we notify customers thirty days ahead.",
    ),
    "A-SUBPROC-NOTICE-90-FALSE": (
        "We notify customers 90 days ahead of engaging a new subprocessor.",
        "A ninety-day notice period applies to new subprocessors.",
    ),
    "A-SUBPROC-DPA-ALL": (
        "Data processing agreements are in place with each subprocessor.",
        "Each of our subprocessors has a DPA with us.",
    ),
    "A-CLOUD-NIMBUS": (
        "Nimbus Cloud hosts all of our production workloads.",
        "Production for all products runs on the Nimbus Cloud platform.",
    ),
    # --- bcdr --------------------------------------------------------------
    "A-BACKUP-REGULAR": (
        "Customer data backups are performed regularly.",
        "We take backups of customer data on a regular basis.",
    ),
    "A-BACKUP-DAILY-35": (
        "All production databases are backed up every day, and each backup is kept for 35 days.",
        "Daily production database backups are retained for thirty-five days.",
    ),
    "A-BACKUP-RET-90-FALSE": (
        "Backup copies are kept for 90 days.",
        "Retention for our backups is ninety days.",
    ),
    "A-BACKUP-CROSS-REGION": (
        "Each backup is also copied to a second region in the same geography.",
        "We keep backup copies in a secondary region within the same geographic area.",
    ),
    "A-RESTORE-TESTED-UNQUAL": (
        "Restores from backup are tested periodically.",
        "We periodically perform test restores to confirm our backups work.",
    ),
    "A-RESTORE-ATLAS-COMET-QUARTERLY": (
        "Atlas and Comet backups go through a restore test every quarter.",
        "We test restoring Atlas and Comet from backup four times a year.",
    ),
    "A-RESTORE-BEACON-ANNUAL": (
        "Beacon restore tests are carried out annually.",
        "Once a year, Beacon backups are test-restored.",
    ),
    "A-RESTORE-ALL-QUARTERLY-OVER": (
        "Backup restores are tested quarterly for every system we run.",
        "All systems undergo restore testing each quarter.",
    ),
    "A-RESTORE-LEGACY-NEVER": (
        "No restore test has ever been done for the legacy billing database.",
        "The billing-legacy database backups have never been test-restored.",
    ),
    "A-DR-PLAN": (
        "A BC/DR plan is maintained and reviewed every year.",
        "Our business continuity and disaster recovery plan is documented and reviewed annually.",
    ),
    "A-DR-MULTI-AZ": (
        "Production is deployed across several availability zones.",
        "Multiple availability zones host our production environment.",
    ),
    "A-DR-FAILOVER-ATLAS-2025": (
        "A full regional failover test of Atlas took place in May 2025.",
        "We carried out a complete region failover exercise for Atlas in May 2025.",
    ),
    "A-DR-FAILOVER-ALL-ANNUAL-OVER": (
        "Every product gets a full DR failover test once a year.",
        "Annual full failover exercises are performed for all of our products.",
    ),
    "A-DR-NO-FAILOVER-BEACON-COMET": (
        "A full failover exercise has not yet been carried out for Beacon or Comet.",
        "Neither Beacon nor Comet has been through a complete DR failover test.",
    ),
    "A-RTO8-RPO24": (
        "We aim to recover within 8 hours with at most 24 hours of data loss (RTO 8h, RPO 24h).",
        "Recovery objectives: eight hours for RTO and twenty-four hours for RPO.",
    ),
    "A-RPO-ATLAS-1H": (
        "Atlas's recovery point objective is one hour, using point-in-time recovery.",
        "Point-in-time recovery limits potential data loss in Atlas to one hour (RPO 1h).",
    ),
    "A-RTO-4H-FALSE": (
        "We guarantee service restoration within four hours (RTO 4h).",
        "A 4-hour RTO is guaranteed by SynthCo.",
    ),
    "A-RPO-1H-ALL-OVER": (
        "All of our products have a one-hour recovery point objective.",
        "Across every service, our RPO is 1 hour.",
    ),
    "A-SLA-ATLAS-999": (
        "For Atlas Enterprise, we contractually commit to 99.9% monthly uptime.",
        "A 99.9% uptime SLA is part of the Atlas Enterprise contract.",
    ),
    "A-SLA-ALL-999-OVER": (
        "Each SynthCo product carries a contractual 99.9% uptime SLA.",
        "A 99.9% availability SLA applies to all of our products.",
    ),
    "A-SLA-BEACON-COMET-NONE": (
        "No contractual uptime SLA is offered for Beacon or for Comet.",
        "Beacon and Comet are not covered by any contractual availability SLA.",
    ),
    "A-SLA-CUSTOMER-9995": (
        "For {customer}, we will commit to 99.95% uptime.",
        "{customer} is guaranteed 99.95% availability.",
    ),
    # --- data_residency ----------------------------------------------------
    "A-RES-ATLAS-BEACON-EU": (
        "Atlas and Beacon store customer data in EU regions.",
        "The EU region is where we host customer data for Atlas and Beacon.",
    ),
    "A-RES-ATLAS-BEACON-EU-ONLY": (
        "All Atlas and Beacon customer data, backups included, stays within EU regions.",
        "Atlas and Beacon customer data, along with every backup of it, is kept exclusively in the EU.",
    ),
    "A-RES-EU-ONLY-ALL-FALSE": (
        "We store all customer data, across every product, only in the EU.",
        "Customer data never resides anywhere but the European Union, for any of our products.",
    ),
    "A-RES-COMET-US-DEFAULT": (
        "Comet's default hosting location for customer data is our US region.",
        "Comet customer data lives in the United States unless a different region is selected.",
    ),
    "A-RES-COMET-EU-OPTION": (
        "Starting March 2026, customers signing up for Comet can opt for hosting in the EU.",
        "An EU region has been selectable for new Comet tenants since March 2026.",
    ),
    "A-RES-COMET-US-ONLY-STALE": (
        "Comet is hosted exclusively in the United States.",
        "The US region is the only place Comet can be hosted.",
    ),
    "A-RES-EU-OR-US": (
        "Customer data resides in the EU or the US, according to which product is used.",
        "Depending on the product, we host customer data in either EU or US regions.",
    ),
    "A-RES-SUPPORT-US-ACCESS": (
        "Our US-based support engineers can access EU-hosted customer data remotely, but only via a support ticket the customer has approved.",
        "EU-hosted customer data may be accessed remotely from the US by support staff, provided the customer has approved the support ticket.",
    ),
    "A-RES-NO-ACCESS-OUTSIDE-EU-FALSE": (
        "EU-hosted customer data cannot be accessed by anyone located outside the EU.",
        "Nobody outside the European Union ever accesses EU customer data.",
    ),
    # --- hr_security -------------------------------------------------------
    "A-HR-BG-EMPLOYEES": (
        "Background checks are carried out on all new employees, subject to local legal limits.",
        "Each employee is background-checked at hire where the law permits.",
    ),
    "A-HR-BG-CONTRACTORS-PROD": (
        "A background check is required for contractors before they are given production access.",
        "Contractors receiving production access are background-screened first.",
    ),
    "A-HR-BG-HIRE-ONLY": (
        "Background screening is done at hire only and is not repeated periodically.",
        "Once someone is hired, we do not perform further periodic background checks.",
    ),
    "A-HR-BG-PERIODIC-FALSE": (
        "Every two years, all staff undergo a new background check.",
        "Background checks for all personnel are refreshed on a two-year cycle.",
    ),
    "A-HR-TRAINING-ANNUAL": (
        "All employees and contractors must complete security awareness training each year.",
        "Yearly security awareness training is required for the entire workforce.",
    ),
    "A-HR-TRAINING-97-2025": (
        "Security awareness training completion for 2025 stood at 97% of the workforce.",
        "In the 2025 cycle, 97% of staff completed the annual security awareness training.",
    ),
    "A-HR-TRAINING-100-FALSE": (
        "All employees, 100% of them, completed security awareness training in 2025.",
        "In 2025, security awareness training was completed by the entire workforce without exception.",
    ),
    "A-HR-NDA-ALL": (
        "Every employee and contractor has signed a confidentiality agreement.",
        "All staff, including contractors, are under signed confidentiality agreements.",
    ),
    "A-HR-AUP": (
        "The acceptable use policy is acknowledged by staff when they join and every year thereafter.",
        "We collect AUP acknowledgements from employees and contractors at hire and annually.",
    ),
    "A-HR-PHISH-QUARTERLY": (
        "Simulated phishing campaigns are sent to the whole workforce every quarter.",
        "We test all staff with phishing simulations on a quarterly basis.",
    ),
    # --- physical ----------------------------------------------------------
    "A-PHYS-NO-DC": (
        "We do not own or operate any data centers.",
        "SynthCo has no data center facilities of its own.",
    ),
    "A-PHYS-CLOUD-INHERITED": (
        "Our cloud provider is responsible for physical data center security, and we review its SOC 2 report every year.",
        "We inherit physical security controls from the cloud provider and examine its SOC 2 report annually.",
    ),
    "A-PHYS-OWN-DC-FALSE": (
        "SynthCo's data centers are secured with biometric access and security guards on our own payroll.",
        "We staff our own data center guards and use biometric entry controls at our facilities.",
    ),
    "A-PHYS-OFFICE-BADGE": (
        "Badge access and a visitor sign-in process are used at both the Lisbon and Austin offices.",
        "Visitors to our Lisbon and Austin offices sign in, and staff enter with badges.",
    ),
    "A-PHYS-NO-PROD-OFFICE": (
        "Production systems are not housed in any of our offices.",
        "None of our production infrastructure sits in an office.",
    ),
    "A-USB-BLOCKED": (
        "MDM blocks USB mass-storage devices on all company laptops.",
        "USB storage cannot be used on SynthCo laptops because our device management blocks it.",
    ),
    "A-REMOVABLE-PROD-PROHIBITED": (
        "Production systems may not be used with removable media.",
        "We prohibit connecting removable storage to production systems.",
    ),
    # --- privacy -----------------------------------------------------------
    "A-PRIV-DPA": (
        "Customers can sign our standard DPA, as SynthCo acts as a processor under GDPR.",
        "SynthCo, a GDPR processor, offers customers its standard data processing agreement.",
    ),
    "A-PRIV-DPO": (
        "SynthCo has a Data Protection Officer in place.",
        "An externally provided DPO has been appointed.",
    ),
    "A-PRIV-NO-SALE": (
        "Selling customer data is something we never do.",
        "SynthCo does not sell any customer data.",
    ),
    "A-PRIV-NO-AI-TRAINING": (
        "Customer data is not used as training data for any machine-learning model.",
        "We never train AI or ML models on customer data.",
    ),
    "A-PRIV-DELETE-30": (
        "We delete customer data within thirty days of termination, and any remaining backups expire within an additional 35 days.",
        "Customer data is removed no later than 30 days after the contract ends; backups age out within a further 35 days.",
    ),
    "A-PRIV-DELETE-IMMEDIATE-FALSE": (
        "As soon as a contract ends, all customer data and all backups of it are deleted immediately.",
        "Contract termination triggers immediate deletion of customer data, backups included.",
    ),
    # --- network -----------------------------------------------------------
    "A-NET-PRIVATE-SUBNETS": (
        "Only our load balancers face the internet; production workloads run in private subnets.",
        "Production servers are placed in private subnets, with load balancers as the sole public entry point.",
    ),
    "A-NET-DEFAULT-DENY": (
        "Our production security groups follow a default-deny model with explicit allow rules.",
        "In production, traffic is denied unless a rule explicitly permits it.",
    ),
    "A-NET-HOSTNAMES": (
        "Production hosts are named <service>-<nn>.prod.int.synthco.example.",
        "We name production servers using the scheme <service>-<nn>.prod.int.synthco.example.",
    ),
    "A-WAF-ATLAS-COMET": (
        "Atlas and Comet traffic passes through a web application firewall.",
        "Both Atlas and Comet are protected by a WAF.",
    ),
    "A-WAF-ALL-OVER": (
        "A WAF protects every one of our public-facing applications.",
        "All public applications we run are behind a web application firewall.",
    ),
    "A-WAF-BEACON-NONE": (
        "No web application firewall currently protects Beacon.",
        "Beacon is not fronted by a WAF today.",
    ),
    "A-DDOS-ALL": (
        "All public endpoints are covered by DDoS protection from our cloud provider.",
        "Cloud DDoS mitigation protects each of our internet-facing endpoints.",
    ),
    # --- vuln_mgmt ---------------------------------------------------------
    "A-PT-ANNUAL": (
        "Every year an outside security firm runs a penetration test against our products.",
        "Annual penetration testing of our products is carried out by an independent third party.",
    ),
    "A-PT-SUMMARY-NDA": (
        "Under NDA, customers can receive the executive summary of our most recent pentest.",
        "The penetration test executive summary is provided to customers once an NDA is in place.",
    ),
    "A-PT-FULL-SHARED-FALSE": (
        "Full penetration test reports are provided to customers upon request.",
        "On request, we hand over the entire pentest report to customers.",
    ),
    "A-PT-FULL-NOT-SHARED": (
        "We keep full penetration test reports internal and do not share them with customers.",
        "Complete pentest reports are not released outside the company.",
    ),
    "A-PT-2024-NO-CRITICAL": (
        "There were no critical findings in our 2024 penetration test.",
        "The 2024 pentest identified zero critical-severity issues.",
    ),
    "A-PT-2025-ONE-CRITICAL": (
        "In the 2025 pentest, a single critical issue was found in Beacon and remediated within five days.",
        "The 2025 penetration test reported one critical Beacon vulnerability, which was fixed in five days.",
    ),
    "A-PT-2025-NO-CRITICAL-FALSE": (
        "There were no critical findings in the 2025 penetration test.",
        "Our 2025 pentest came back with zero critical issues.",
    ),
    "A-VULN-NO-CRITICAL-FALSE": (
        "No critical vulnerabilities exist in our environment.",
        "We currently have no open critical vulnerabilities anywhere.",
    ),
    "A-VULN-SLA-7-30-90": (
        "We remediate critical vulnerabilities within 7 days, high within 30 days and medium within 90 days.",
        "Remediation SLAs are seven days for critical, thirty days for high and ninety days for medium severity.",
    ),
    "A-VULN-SLA-14-45-STALE": (
        "Critical vulnerabilities are remediated within 14 days and highs within 45 days.",
        "Our remediation SLAs are 14 days for critical issues and 45 days for high-severity issues.",
    ),
    "A-VULN-SLA-CRIT-24H-FALSE": (
        "Critical vulnerabilities are remediated within one day.",
        "Any critical vulnerability is patched in 24 hours or less.",
    ),
    "A-VULN-SLA-ALWAYS-MET-OVER": (
        "We have a perfect record of meeting our remediation SLAs.",
        "Every vulnerability is fixed within its SLA, every time.",
    ),
    "A-VULN-SLA-ADHERENCE-92": (
        "92% of critical vulnerabilities in 2025 were fixed within the seven-day SLA.",
        "For 2025, the share of critical findings remediated within 7 days was 92 percent.",
    ),
    "A-VULN-SCAN-WEEKLY": (
        "Authenticated vulnerability scans of production infrastructure are run every week.",
        "Each week we perform credentialed vulnerability scans of our production infrastructure.",
    ),
    "A-VULN-CONTAINER-SCAN": (
        "CI scans the Atlas and Comet container images for vulnerabilities.",
        "Vulnerability scanning of container images is part of the Atlas and Comet CI pipelines.",
    ),
    "A-VDP": (
        "Our vulnerability disclosure policy, with a security.txt file, is publicly available.",
        "We have published a vulnerability disclosure policy and a security.txt for researchers.",
    ),
    "A-BUG-BOUNTY-NONE": (
        "We have no paid bug bounty program open to the public.",
        "A public bug bounty program is not something SynthCo operates.",
    ),
    "A-BUG-BOUNTY-FALSE": (
        "SynthCo runs a bug bounty program that is open to the public.",
        "We pay researchers through a public bug bounty program.",
    ),
    "A-PATCH-MONTHLY-PRODUCTS": (
        "Production hosts for Atlas, Beacon and Comet receive OS patches every month.",
        "Every month, we apply OS patches to the Atlas, Beacon and Comet production hosts.",
    ),
    "A-PATCH-ALL-MONTHLY-OVER": (
        "Each production system is patched every month.",
        "OS patches are applied to all production systems monthly.",
    ),
    "A-PATCH-LEGACY-EOL": (
        "BaseOS 7, the end-of-life OS under our legacy billing service, has unpatched critical CVEs.",
        "The legacy billing hosts run end-of-life BaseOS 7 and have open critical vulnerabilities that cannot be patched.",
    ),
    # --- compliance --------------------------------------------------------
    "A-SOC2-ATLAS-BEACON": (
        "Atlas and Beacon are covered by our SOC 2 Type II report.",
        "The scope of our SOC 2 Type II audit includes Atlas and Beacon.",
    ),
    "A-SOC2-ALL-OVER": (
        "Every one of our products, Comet included, is within the scope of our current SOC 2 Type II report.",
        "Our SOC 2 Type II report already covers the full product portfolio.",
    ),
    "A-SOC2-COMET-PLANNED": (
        "Comet has been brought into scope for the 2026 SOC 2 audit period, and we expect that report in early 2027.",
        "The SOC 2 report covering Comet will be for the 2026 period and is expected to be issued early in 2027.",
    ),
    "A-SOC2-NDA": (
        "Customers can receive our SOC 2 Type II report under NDA.",
        "Our SOC 2 report is shared with customers who sign a non-disclosure agreement.",
    ),
    "A-ISO-NOT-CERTIFIED": (
        "SynthCo does not hold ISO 27001 certification.",
        "We are not certified against ISO/IEC 27001.",
    ),
    "A-ISO-CERTIFIED-FALSE": (
        "We are certified to ISO/IEC 27001.",
        "SynthCo holds an ISO 27001 certificate.",
    ),
    # --- hosting / applicability --------------------------------------------
    "A-SAAS-ONLY": (
        "Not applicable: we deliver our products only as SaaS and offer no on-premises version.",
        "This doesn't apply, because SynthCo is SaaS-only and there is nothing for customers to install on-premises.",
    ),
    "A-ONPREM-FALSE": (
        "Customers can install our products on-premises in their own data centers.",
        "We offer a customer-hosted, on-premises deployment option.",
    ),
    "A-NO-MOBILE-APP": (
        "N/A, because SynthCo does not provide mobile apps.",
        "We don't offer mobile applications; access is through the web only.",
    ),
    "A-NO-CARDHOLDER-DATA": (
        "SynthCo does not store, process or transmit cardholder data; payments are handled by an external payment processor.",
        "Not applicable: card payments are handled entirely by a third-party processor, so no payment card data reaches our systems.",
    ),
    "A-NO-PHI": (
        "Protected health information is not processed by SynthCo.",
        "N/A, because we do not process any PHI.",
    ),
    # --- noise ---------------------------------------------------------------
    "A-NOISE-WHITEPAPER": (
        "Further detail is provided in our security whitepaper.",
        "Our security whitepaper describes this in more detail.",
    ),
    "A-NOISE-CONTACT": (
        "Please email security@synthco.example with any further questions.",
        "Additional information can be requested from security@synthco.example.",
    ),
    "A-NOISE-SEE-SOC2": (
        "Refer to our SOC 2 report for a fuller description of this control.",
        "Our SOC 2 report describes this control in more detail.",
    ),
}
