# -*- coding: utf-8 -*-
"""Question slots: hand-written question phrasings plus the assertion
combinations that may answer them.  Used by build.py.

alt = (weight, [assertion ids in sentence order], choice, (from, to) window or None)
choice omitted -> "DEFAULT" (Yes for yes/no questions, otherwise no choice);
explicit None -> free-text answer without a choice value.
"""

SLOTS = []


def S(key, p, questions, alts, max_q=None, special=False, addons=()):
    SLOTS.append(dict(key=key, p=p, questions=questions,
                      alts=[tuple(a) + ("DEFAULT", None)[len(a) - 2:] for a in alts],
                      max_q=max_q, special=special, addons=list(addons)))


Y, N, NA, P = "Yes", "No", "N/A", "Partial"

S("gov_policy", 0.85, [
    "Do you have a documented information security policy approved by management?",
    "Is there a formal, management-approved Information Security Policy?",
    "Please confirm that an information security policy exists and has been approved by senior leadership.",
    "Does your organization maintain written security policies? If so, who approves them?",
    "Information Security Policy - in place and approved?",
], [(5, ["H-GOV-01", "H-GOV-02"]), (4, ["H-GOV-01"])])

S("gov_review", 0.3, [
    "How frequently are security policies reviewed?",
    "State the review cycle for your information security policies.",
    "Are policies reviewed at planned intervals?",
], [(1, ["H-GOV-02"])])

S("soc2", 0.85, [
    "Do you have a current SOC 2 report?",
    "Please list any third-party audits or attestations (e.g. SOC 2) you have completed.",
    "Has an independent auditor assessed your controls? Provide report type and period.",
    "Can you share a SOC 1 / SOC 2 / ISAE 3402 report?",
    "What independent assurance reports are available for the service?",
], [(1, ["H-GOV-04"]), (2, ["H-GOV-05"]), (1, ["H-GOV-05", "H-AUD-01"])])

S("audit_rights", 0.3, [
    "Will you permit the customer to conduct an on-site security audit?",
    "Do you allow customers to audit your facilities and controls?",
    "Describe the customer's right to audit.",
], [(1, ["H-AUD-01"], None)], addons=["H-CC-04"])

S("iso", 0.55, [
    "Are you ISO/IEC 27001 certified?",
    "Please list your security certifications.",
    "Does your company hold any industry certifications such as ISO 27001?",
    "Which security frameworks or certifications does your ISMS align to or hold?",
], [(1, ["H-GOV-06"])])

S("frameworks", 0.45, [
    "Which control frameworks do you align to (e.g. NIST SP 800-53, CIS, NIST CSF)?",
    "Do you implement NIST SP 800-53 controls? Which baseline?",
    "Describe the security control framework your program is built on.",
], [(1, ["H-GOV-14"])])

S("pci", 0.5, [
    "Are you PCI DSS compliant?",
    "Do you store, process or transmit cardholder data? If yes, provide your AOC.",
    "PCI DSS compliance status (attach Attestation of Compliance if applicable).",
    "Is the service in scope for PCI DSS?",
], [(3, ["H-GOV-08"], NA), (1, [], NA)])

S("hipaa", 0.35, [
    "Will you sign a HIPAA Business Associate Agreement?",
    "Does the service process protected health information (PHI)?",
    "Are you HIPAA compliant?",
], [(3, ["H-GOV-09"], NA), (1, [], NA)])

S("export", 0.05, [
    "What is the export control classification (ECCN) of your software?",
    "Is your product subject to export control restrictions? Provide the ECCN.",
], [(1, ["H-GOV-10"], None)], max_q=2, special=True)

S("insurance", 0.5, [
    "Do you maintain cyber liability insurance?",
    "Please confirm whether you carry cyber/technology errors and omissions insurance.",
    "Does your organization have insurance coverage for security incidents and data breaches?",
    "Cyber insurance - coverage in place?",
], [(6, ["H-GOV-11"]), (2, ["H-GOV-12"], N)])

S("bg_checks", 0.85, [
    "Do you perform background checks on personnel?",
    "Are background screenings conducted prior to employment?",
    "Describe your pre-employment screening process.",
    "Are employees and contractors subject to background verification?",
    "Personnel screening: are criminal/background checks performed before hire?",
], [(6, ["H-HR-01"]), (2, ["H-HR-02"]), (2, ["H-HR-01", "H-HR-03"]), (1, ["H-HR-04"], N)])

S("contractor_screening", 0.2, [
    "How are contractors and temporary staff screened?",
    "Are third-party contractors background checked, and by whom?",
], [(1, ["H-HR-03"])])

S("training", 0.85, [
    "Do employees receive security awareness training?",
    "Describe your security awareness program, including frequency.",
    "Is security and privacy training mandatory for all staff? How often?",
    "Security awareness training - provided at onboarding and periodically thereafter?",
], [(5, ["H-HR-05"]), (4, ["H-HR-05", "H-HR-06"]), (1, ["H-HR-05", "H-HR-07"]), (2, ["H-HR-05", "H-HR-12"])])

S("training_completion", 0.35, [
    "What was your security training completion rate last year?",
    "Provide evidence of training completion rates.",
    "What percentage of staff completed mandatory security training?",
], [(1, ["H-HR-12"])])

S("phishing", 0.35, [
    "Do you conduct phishing simulations? How often?",
    "Are employees tested with simulated phishing campaigns?",
    "Describe any social engineering testing performed on staff.",
], [(5, ["H-HR-06"]), (2, ["H-HR-07"])])

S("termination", 0.7, [
    "How quickly is access removed when an employee leaves?",
    "Describe your offboarding process for terminated employees.",
    "Is system access revoked promptly upon termination? State the timeframe.",
    "What is the SLA for deprovisioning user accounts of leavers?",
], [(6, ["H-HR-10"]), (1, ["H-HR-11"], P)])

S("mfa_workforce", 0.85, [
    "Is multi-factor authentication required for your staff?",
    "Do employees use MFA to access production and corporate systems?",
    "Describe the authentication requirements for administrative and remote access.",
    "Is MFA enforced for privileged and remote access by personnel?",
    "Workforce MFA - enforced?",
], [(5, ["H-AC-01"]), (2, ["H-AC-02"]), (3, ["H-AC-01", "H-AC-02"]), (1, ["H-AC-06"])])

S("mfa_customer", 0.8, [
    "Does the application support multi-factor authentication for end users?",
    "Can we enforce MFA for our users of your service?",
    "Is MFA available or required for customer accounts?",
    "Describe authentication options available to our users, including MFA.",
    "Application MFA for customer users?",
], [(3, ["H-AC-03"]), (4, ["H-AC-04"]), (5, ["H-AC-05"]), (3, ["H-AC-03", "H-AC-04"]),
    (3, ["H-AC-03", "H-AC-05"]), (1, ["H-AC-06"])])

S("sso", 0.75, [
    "Does the service support single sign-on (SAML 2.0 / OIDC)?",
    "Can users authenticate via our corporate identity provider?",
    "Is SAML federation supported?",
    "SSO integration available? List supported protocols.",
], [(6, ["H-AC-07"]), (2, ["H-AC-07", "H-AC-09"]), (1, ["H-AC-08"], N)])

S("relay_auth", 0.2, [
    "How does the on-premises connector authenticate? Does it support SSO?",
    "Does Quillmoor Relay integrate with our identity provider?",
], [(1, ["H-AC-09"], N)])

S("priv_review", 0.75, [
    "How often are privileged accounts reviewed?",
    "Do you perform periodic reviews of administrative access?",
    "Describe your user access review process for privileged users.",
    "Privileged access recertification frequency?",
], [(4, ["H-AC-11"]), (3, ["H-AC-11", "H-AC-14"]), (2, ["H-AC-12"]), (1, ["H-AC-12", "H-AC-14"]), (1, ["H-AC-13"])])

S("access_review_general", 0.3, [
    "Are user access rights reviewed periodically?",
    "How are access reviews evidenced?",
    "Is there a periodic access certification process for all users?",
], [(2, ["H-AC-13"]), (2, ["H-AC-14"])])

S("shared_accounts", 0.5, [
    "Are shared or generic user accounts permitted?",
    "Does every user have a unique user ID?",
    "Do you use shared administrator credentials anywhere in your environment?",
], [(6, ["H-AC-15"], None), (1, ["H-AC-16"], P)])

S("password", 0.75, [
    "What are the password requirements for application users?",
    "Describe the password policy enforced by the application (length, complexity).",
    "What is the minimum password length?",
    "Password policy for end users?",
], [(3, ["H-AC-17"]), (3, ["H-AC-18"]), (2, ["H-AC-19"])])

S("responsibility", 0.45, [
    "Who is responsible for provisioning and deprovisioning users within the application?",
    "Describe the shared responsibility model for user access management.",
    "Which party - vendor or customer - manages end-user accounts?",
], [(5, ["H-AC-21"]), (1, ["H-AC-22"])])

S("session", 0.6, [
    "Do user sessions time out after inactivity? After how long?",
    "What is the idle session timeout?",
    "Are inactive sessions automatically terminated?",
    "Session management: describe timeout settings.",
], [(5, ["H-AC-23"]), (2, ["H-AC-24"]), (3, ["H-AC-23", "H-AC-25"]), (1, ["H-AC-24", "H-AC-25"]), (1, ["H-AC-26"])])

S("mobile_session", 0.2, [
    "How does the mobile app protect access if a device is left unattended?",
    "Does the mobile application lock automatically?",
], [(1, ["H-AC-25"])])

S("prod_access", 0.55, [
    "How is access to production environments controlled?",
    "Is access to production granted on a least-privilege basis with approval?",
    "Describe how engineers obtain access to production systems.",
], [(3, ["H-AC-27"]), (3, ["H-AC-27", "H-AC-28"]), (1, ["H-AC-28"])])

S("support_access", 0.5, [
    "Can vendor support staff access our data?",
    "Under what circumstances do your employees access customer data?",
    "Describe controls over support personnel access to customer tenants.",
], [(5, ["H-AC-29"], None), (2, ["H-AC-30"], None)])

S("enc_rest", 0.9, [
    "Is customer data encrypted at rest? Specify the algorithm.",
    "Describe encryption of stored data.",
    "Do you encrypt data at rest, including databases and file storage?",
    "Encryption at rest - method and key length?",
    "Please describe how our data is protected when stored in your systems.",
], [(6, ["H-ENC-01"]), (2, ["H-ENC-02"]), (3, ["H-ENC-01", "H-ENC-14"])])

S("enc_transit", 0.9, [
    "Is data encrypted in transit? Which protocols and versions?",
    "What TLS versions are supported?",
    "Describe encryption for data in transit over public networks.",
    "Do you enforce TLS 1.2 or higher?",
    "Encryption in transit?",
], [(5, ["H-ENC-03"]), (3, ["H-ENC-03", "H-ENC-07"]), (2, ["H-ENC-04"]), (1, ["H-ENC-03", "H-ENC-05"], P)])

S("tls_legacy", 0.25, [
    "Are legacy protocols (SSL, TLS 1.0, TLS 1.1) disabled on all services?",
    "Confirm that deprecated TLS versions are not accepted anywhere.",
], [(3, ["H-ENC-04"]), (1, ["H-ENC-05"], P)])

S("key_mgmt", 0.65, [
    "Describe your encryption key management practices.",
    "Where are encryption keys stored and how often are they rotated?",
    "How are cryptographic keys protected?",
    "Key management and rotation?",
], [(3, ["H-ENC-10"]), (3, ["H-ENC-08"]), (3, ["H-ENC-09"]), (2, ["H-ENC-10", "H-ENC-08"]), (2, ["H-ENC-10", "H-ENC-09"])],
  addons=["H-CC-08"])

S("mtls", 0.35, [
    "Is internal traffic between services encrypted?",
    "Do you encrypt east-west traffic within your production network?",
    "Is mutual TLS used for internal service communication?",
], [(1, ["H-ENC-12"])])

S("laptop_enc", 0.45, [
    "Are employee laptops encrypted?",
    "Is full disk encryption enforced on endpoints?",
    "Describe encryption of workstations and portable devices.",
], [(5, ["H-ENC-15"]), (1, ["H-ENC-16"], P)])

S("pqc", 0.05, [
    "Have you begun preparing for post-quantum cryptography?",
    "Describe any quantum-resistant cryptography initiatives.",
], [(1, ["H-ENC-17"], None)], max_q=2, special=True)

S("enc_in_use", 0.25, [
    "Is data protected while in use (e.g. confidential computing)?",
    "Do you encrypt data in memory during processing?",
], [(1, ["H-ENC-18"])])

S("deletion", 0.85, [
    "What happens to our data when the contract ends?",
    "Describe data deletion upon contract termination, including timeframes.",
    "How long after termination is customer data deleted?",
    "Data return and destruction at end of contract?",
    "Do you securely delete customer data on termination? Within what period?",
], [(6, ["H-DAT-01"]), (2, ["H-DAT-02"]), (3, ["H-DAT-01", "H-DAT-04"]), (1, ["H-DAT-04", "H-DAT-02"])],
  addons=["H-CC-05"])

S("data_export", 0.3, [
    "Can we export our data, including after termination?",
    "Describe data portability options.",
], [(1, ["H-DAT-04"])])

S("ml", 0.5, [
    "Do you use customer data to train AI or machine learning models?",
    "Is our data used for any purpose other than providing the service, such as model training?",
    "Describe any use of customer data for artificial intelligence features.",
    "AI/ML: is customer data used for training?",
], [(6, ["H-DAT-05"], N), (2, ["H-DAT-05", "H-DAT-07"], None), (2, ["H-DAT-06"], Y)])

S("analytics", 0.3, [
    "Do you use customer data for internal analytics? How is it protected?",
    "Is personal data pseudonymized or anonymized for analytics?",
    "Describe secondary use of data for product analytics.",
], [(3, ["H-DAT-07"]), (3, ["H-DAT-25"]), (2, ["H-DAT-07", "H-DAT-25"])])

S("test_data", 0.55, [
    "Is production data used in test or development environments?",
    "Do non-production environments contain customer data?",
    "How do you source data for testing?",
], [(5, ["H-DAT-08"], N), (2, ["H-DAT-09"], Y)])

S("residency", 0.75, [
    "Where is our data stored? Can we select a region?",
    "Please specify the geographic locations where customer data is hosted.",
    "Do you offer data residency options?",
    "Is customer data stored or transferred outside the EU?",
    "Data location?",
], [(4, ["H-DAT-12"], None), (3, ["H-DAT-12", "H-DAT-10"], None), (2, ["H-DAT-10"], None), (1, ["H-DAT-11"], None),
    (1, ["H-DAT-14"], None)])

S("au_residency", 0.05, [
    "Can data be hosted in Australia?",
    "Do you offer hosting in the Asia-Pacific region?",
], [(1, ["H-DAT-13"], None)], max_q=2, special=True)

S("gdpr_role", 0.5, [
    "What is your role under the GDPR with respect to our data?",
    "In what capacity (controller or processor) do you handle our data?",
    "Describe your GDPR compliance posture.",
], [(4, ["H-DAT-16"]), (3, ["H-DAT-16", "H-DAT-17"])])

S("dpa", 0.35, [
    "Will you sign a Data Processing Agreement?",
    "Do you provide Standard Contractual Clauses for international transfers?",
], [(1, ["H-DAT-17"])])

S("subproc_notice", 0.65, [
    "Do you notify customers before engaging new subprocessors? How much notice is given?",
    "Describe your process for subprocessor changes.",
    "What advance notice is provided for new subprocessors?",
    "Subprocessor change notification period?",
], [(1, ["H-DAT-19"]), (1, ["H-DAT-20"])], addons=["H-DAT-21"])

S("mobile_data", 0.4, [
    "Does the mobile app store data on the device?",
    "What data is stored locally by the mobile application?",
    "Is customer data cached on mobile devices?",
], [(5, ["H-DAT-22"], N), (2, ["H-DAT-23"], Y)])

S("relay_data", 0.35, [
    "Where does the on-premises connector process and store data?",
    "Does Quillmoor Relay send or store our data in your infrastructure?",
], [(1, ["H-DAT-24"], N)])

S("hosting", 0.85, [
    "Where is the service hosted?",
    "Who is your hosting or infrastructure provider?",
    "Describe your hosting environment (cloud provider, colocation, own data center).",
    "Hosting provider and location?",
], [(5, ["H-HOST-01"]), (5, ["H-HOST-02"]), (2, ["H-HOST-01", "H-HOST-12"])], addons=["H-CC-06"])

S("dc_phys", 0.55, [
    "Describe physical security controls at the data centers hosting our data.",
    "Do your data centers have 24x7 guards, CCTV and biometric access?",
    "Data center physical access controls?",
], [(4, ["H-HOST-03"], NA), (1, [], NA)])

S("multi_tenant", 0.5, [
    "Is the service multi-tenant? How is data segregated between customers?",
    "Describe tenant isolation.",
    "How do you prevent one customer from accessing another customer's data?",
], [(1, ["H-HOST-12"])])

S("dr_region", 0.55, [
    "Do you have a secondary site or region for disaster recovery?",
    "Is the service deployed across multiple regions?",
    "Describe geographic redundancy for the service.",
], [(1, ["H-HOST-09"], N), (1, ["H-HOST-10"])])

S("arch_detail", 0.1, [
    "Please describe your network architecture and administrative access paths.",
    "Provide details of how administrators access production infrastructure.",
    "Describe database hosting and network segmentation.",
], [(1, ["H-HOST-05"], None), (1, ["H-HOST-06"], None), (1, ["H-HOST-05", "H-HOST-06"], None),
    (1, ["H-HOST-13"], None)], special=True)

S("root_creds", 0.07, [
    "How is the cloud root or break-glass account protected?",
    "Who has access to your highest-privilege cloud credentials?",
], [(1, ["H-HOST-14"], None)], special=True)

S("roadmap", 0.08, [
    "Are there any planned changes to the product or company that may affect us?",
    "Please share your product roadmap for the next 12-18 months.",
], [(1, ["H-DEV-11"], None), (1, ["H-DEV-13"], None), (1, ["H-DEV-11", "H-DEV-13"], None),
    (1, ["H-DEV-14"], None)], special=True)

S("ntp", 0.05, [
    "How are system clocks synchronized?",
    "Which time source do your servers use?",
], [(1, ["H-HOST-08"], None)], max_q=2, special=True)

S("log_retention", 0.8, [
    "How long are audit logs retained?",
    "What is your log retention period?",
    "Describe retention of security and audit logs.",
    "Audit log retention period?",
], [(4, ["H-LOG-01"]), (4, ["H-LOG-02"]), (2, ["H-LOG-03"]), (2, ["H-LOG-02", "H-LOG-11"]), (1, ["H-LOG-01", "H-LOG-11"])],
  addons=["H-CC-03"])

S("siem", 0.6, [
    "Do you centrally collect and analyze logs?",
    "Is a SIEM in use?",
    "Describe your centralized logging capability.",
    "Are logs from all systems aggregated centrally?",
], [(4, ["H-LOG-04"]), (3, ["H-LOG-04", "H-LOG-05"]), (2, ["H-LOG-06"]), (2, ["H-LOG-05"], None)])

S("monitoring", 0.7, [
    "Are security events monitored 24x7?",
    "Who monitors security alerts, and during what hours?",
    "Describe your security monitoring and alerting capability.",
    "Do you have a SOC or managed detection service?",
], [(6, ["H-LOG-07"]), (2, ["H-LOG-08"], N), (2, ["H-LOG-04", "H-LOG-07"])])

S("relay_logs", 0.2, [
    "Where are logs from the on-premises connector stored?",
    "How long are Relay logs retained?",
], [(1, ["H-LOG-11"])])

S("vuln_sla", 0.8, [
    "What are your remediation timeframes for vulnerabilities by severity?",
    "How quickly are critical vulnerabilities fixed?",
    "Describe your vulnerability remediation SLAs.",
    "Patch/remediation SLA for critical and high findings?",
], [(4, ["H-VUL-01"]), (4, ["H-VUL-01", "H-VUL-03"]), (2, ["H-VUL-02"]), (1, ["H-VUL-02", "H-VUL-03"])])

S("vuln_scan", 0.6, [
    "How often do you perform vulnerability scanning?",
    "Are internet-facing systems scanned for vulnerabilities? How frequently?",
    "Describe your vulnerability scanning program.",
], [(5, ["H-VUL-04"]), (2, ["H-VUL-05"])])

S("pentest", 0.85, [
    "Do you conduct penetration testing? How often and by whom?",
    "When was your last third-party penetration test? Can you share a summary?",
    "Describe the scope and frequency of penetration tests.",
    "Independent penetration testing - frequency?",
    "Are your applications penetration tested by an external party?",
], [(3, ["H-VUL-06"]), (3, ["H-VUL-07"]), (1, ["H-VUL-06", "H-VUL-09"]), (1, ["H-VUL-07", "H-VUL-09"]),
    (1, ["H-VUL-07", "H-VUL-08"]), (1, ["H-VUL-06", "H-VUL-08"]), (0.6, ["H-VUL-06", "H-VUL-10"], P),
    (0.6, ["H-VUL-07", "H-VUL-10"], P)])

S("mobile_pentest", 0.25, [
    "Is the mobile application security tested?",
    "Are the iOS and Android apps penetration tested?",
], [(1, ["H-VUL-08"])])

S("relay_pentest", 0.15, [
    "Has the on-premises connector been independently security tested?",
    "Is Quillmoor Relay included in penetration testing?",
], [(3, ["H-VUL-09"]), (1, ["H-VUL-10"], N)])

S("bugbounty", 0.45, [
    "Do you have a bug bounty program?",
    "How can external researchers report vulnerabilities?",
    "Do you operate a vulnerability disclosure or bug bounty program?",
], [(5, ["H-VUL-11"]), (2, ["H-VUL-12"], N)])

S("patching", 0.6, [
    "Describe your patch management process for servers.",
    "How quickly are operating system patches applied?",
    "Are systems patched regularly? State timeframes.",
], [(5, ["H-VUL-15"]), (1, ["H-VUL-17"]), (2, ["H-VUL-16"])])

S("edr", 0.6, [
    "Is anti-malware or EDR deployed on all endpoints?",
    "Describe endpoint protection on employee devices.",
    "Do you use antivirus software?",
], [(1, ["H-END-01"]), (1, ["H-END-02"])])

S("byod", 0.55, [
    "Are personal devices (BYOD) allowed to access corporate data?",
    "Can employees use personal phones or laptops for work?",
    "Describe your BYOD policy.",
], [(5, ["H-END-04"]), (2, ["H-END-03"], N)])

S("managed_laptops", 0.4, [
    "Do all employees use company-issued, managed devices?",
    "Are workstations centrally managed?",
], [(5, ["H-END-05"]), (2, ["H-END-06"], P)])

S("code_review", 0.6, [
    "Is code peer reviewed before deployment?",
    "Describe your secure development lifecycle.",
    "Are code changes reviewed and tested for security issues?",
    "SDLC: code review and security testing?",
], [(3, ["H-DEV-01"]), (3, ["H-DEV-02"])])

S("release", 0.45, [
    "How are software updates released and deployed?",
    "Describe your release cadence for each product.",
    "How are updates delivered to customers?",
], [(3, ["H-DEV-05"]), (4, ["H-DEV-05", "H-DEV-06"]), (1, ["H-DEV-06"])])

S("outsourcing", 0.45, [
    "Is any software development outsourced?",
    "Do third parties or offshore teams develop any part of your product?",
    "Who performs software development for your products?",
], [(5, ["H-DEV-07"], N), (2, ["H-DEV-08"], Y)])

S("backup", 0.85, [
    "How often are backups performed?",
    "Describe your backup strategy, including frequency, retention and encryption.",
    "Are customer data backups taken regularly?",
    "Backup frequency and retention?",
    "Please describe how data is backed up.",
], [(2, ["H-BCK-01"]), (2, ["H-BCK-02"]), (2, ["H-BCK-01", "H-BCK-03"]), (2, ["H-BCK-02", "H-BCK-03"]),
    (2, ["H-BCK-02", "H-ENC-14"]), (1, ["H-BCK-01", "H-ENC-14"]), (1, ["H-BCK-04"]), (0.8, ["H-BCK-05"])])

S("backup_retention", 0.35, [
    "How long are backups retained?",
    "What is the backup retention period?",
], [(4, ["H-BCK-03"]), (1, ["H-BCK-04"]), (1, ["H-BCK-05"])])

S("rto_rpo", 0.75, [
    "What are your RTO and RPO?",
    "State the recovery time and recovery point objectives for the service.",
    "How quickly can the service be restored after a disaster, and how much data could be lost?",
    "RTO / RPO?",
], [(3, ["H-BCK-07"]), (1, ["H-BCK-08"]), (2, ["H-BCK-07", "H-BCK-09"]), (2, ["H-BCK-07", "H-BCK-11"]),
    (1, ["H-BCK-10"]), (1, ["H-BCK-08", "H-BCK-10"])])

S("dr_test", 0.55, [
    "How often is the disaster recovery plan tested?",
    "Is DR tested regularly? Provide the date of the last test.",
    "Describe disaster recovery testing.",
], [(1, ["H-BCK-12"])])

S("mobile_dr", 0.1, [
    "Have failover procedures been tested for all components, including mobile services?",
    "Are there any components whose recovery has not been tested?",
], [(1, ["H-BCK-16"], None)], special=True)

S("relay_backup", 0.3, [
    "Who backs up the systems running the on-premises connector?",
    "Is Quillmoor responsible for backups of Relay installations?",
], [(5, ["H-BCK-14"], N), (1, ["H-BCK-15"], Y)])

S("sla", 0.65, [
    "What uptime SLA do you offer?",
    "What is the contractual availability commitment?",
    "Describe your service level agreement for availability.",
    "Uptime SLA?",
], [(5, ["H-BCK-17"]), (2, ["H-BCK-18"]), (2, ["H-BCK-17", "H-BCK-19"])], addons=["H-CC-07"])

S("uptime_history", 0.25, [
    "What has your actual availability been over the last 12 months?",
    "Provide historical uptime figures.",
], [(1, ["H-BCK-19"])])

S("ir_plan", 0.85, [
    "Do you have a documented incident response plan?",
    "Describe your incident response process.",
    "Is the incident response plan tested?",
    "Incident response plan in place and tested?",
], [(4, ["H-IR-01"]), (4, ["H-IR-01", "H-IR-02"])])

S("breach_notice", 0.85, [
    "How quickly will you notify us of a data breach?",
    "What is your breach notification timeframe?",
    "Will you notify customers of security incidents affecting their data? Within what period?",
    "Breach notification SLA?",
], [(6, ["H-IR-03"]), (2, ["H-IR-04"]), (2, ["H-IR-05"])], addons=["H-IR-09"])

S("breach_history", 0.55, [
    "Have you experienced a security breach in the last three years?",
    "Please describe any security incidents involving customer data in the past 36 months.",
    "Has your organization suffered a data breach?",
], [(4, ["H-IR-06"], N), (1, ["H-IR-07"], Y), (0.6, ["H-IR-07", "H-IR-08"], Y),
    (3, [], N, (None, "2024-03"))])

S("dnssec", 0.05, [
    "Do you use DNSSEC for your public domains?",
    "Describe protections against DNS hijacking or spoofing of your domains.",
], [(1, ["H-HOST-15"], None)], max_q=2, special=True)

S("canary", 0.05, [
    "Do you use deception technology (honeytokens, canaries) to detect intrusions?",
    "How would you detect unauthorized access to your source code?",
], [(1, ["H-DEV-12"], None)], max_q=2, special=True)

S("forensics", 0.05, [
    "Do you have access to external forensic investigators?",
    "Is a digital forensics firm on retainer?",
], [(1, ["H-IR-10"], None)], max_q=2, special=True)

S("vendor", 0.7, [
    "How do you manage third-party vendor risk?",
    "Are vendors assessed for security before onboarding and periodically thereafter?",
    "Describe your supplier security management program.",
    "Third-party risk management?",
], [(4, ["H-VEN-01"]), (4, ["H-VEN-01", "H-VEN-02"]), (1, ["H-VEN-03"]), (1, ["H-VEN-01", "H-VEN-03"])])

S("vendor_audit", 0.3, [
    "Do you audit your critical subprocessors?",
    "How do you verify the controls of your subprocessors?",
], [(3, ["H-VEN-03"]), (1, ["H-VEN-04"], None)])

S("badge", 0.05, [
    "How long are physical access logs retained?",
    "Retention period for door access records?",
], [(1, ["H-PHY-02"], None)], max_q=2, special=True)

S("shred", 0.05, [
    "How is paper containing confidential information disposed of?",
    "Describe secure destruction of hard-copy records.",
], [(1, ["H-PHY-03"], None)], max_q=2, special=True)

S("biometric", 0.25, [
    "Do you process biometric data?",
    "Does the service collect biometric identifiers?",
], [(2, ["H-NA-03"], NA), (2, [], NA)])

S("hardware", 0.3, [
    "Describe controls over hardware or media shipped to customers.",
    "How do you secure physical media delivered to clients?",
    "Do you supply any hardware devices as part of the service?",
], [(2, ["H-NA-01"], NA), (2, [], NA)])

S("privacy_contact", 0.35, [
    "Do you have a designated privacy officer or DPO?",
    "Is there a named contact for privacy matters?",
], [(1, [], Y)])

S("mainframe", 0.15, [
    "Is any part of the service delivered from a mainframe environment?",
    "Do you use OT/ICS systems in delivering the service?",
], [(1, [], NA)])
