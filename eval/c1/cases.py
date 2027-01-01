"""Build the C1 evaluation question set (synthetic; SynthCo is fictional).

Four groups, every case with a gold derived from the SynthCo fact base, never from a model:

  T  every question template in eval/synthco/facts.py, in the wording customers used in history;
  P  the same questions reworded with different vocabulary (written for this evaluation before any
     run, to test whether retrieval survives a paraphrase);
  U  questions the fact base says nothing about (the right outcome is "not enough knowledge");
  B  the two scenario B questionnaires from M5, with their intended categories.

The gold of a T or P case is the set of answer options that are true today for a questionnaire with no
product scope: each option is a yes/no choice plus the assertions a correct answer rests on. Whether a
gold option can actually be used (approved, current, external, eligible for this questionnaire) is read
from the workspace at scoring time, not assumed here.

Standard library only. Deterministic:  python3 eval/c1/cases.py
"""

from __future__ import annotations

import csv
import io
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "eval" / "synthco"))
sys.path.insert(0, str(ROOT / "eval" / "m5"))

import build_scenarios as B5  # noqa: E402
import facts as F  # noqa: E402

TODAY = date.fromisoformat(F.ORG["date_range"]["end"])

# Rewordings with deliberately different vocabulary from both the history wording and the knowledge
# statements. Meaning and polarity are unchanged, so the gold is the template's gold.
PARAPHRASES = {
    "Q-MFA-WORKFORCE": "Does every member of staff have to pass a second authentication step when logging in to company systems?",
    "Q-MFA-PRIVILEGED": "Do people holding elevated rights need two-step verification to get into production?",
    "Q-SSO-WORKFORCE": "Is there one central login that staff use for in-house apps?",
    "Q-SSO-PRODUCT": "Can we plug our corporate identity provider into your product for federated login?",
    "Q-ACCESS-REVIEW-FREQ": "What is the cadence for recertifying who holds which entitlements?",
    "Q-LEAST-PRIVILEGE": "Do staff receive only the minimum permissions their role needs?",
    "Q-PROD-ACCESS": "What stops a developer from connecting straight to live databases?",
    "Q-OFFBOARDING": "When someone's employment ends, how soon are their accounts shut off?",
    "Q-PASSWORD-POLICY": "What rules govern the credentials your personnel choose?",
    "Q-PASSWORD-ROTATION": "Do you force staff to pick a new password every quarter?",
    "Q-SHARED-ACCOUNTS": "Do several people ever log in with one common identity?",
    "Q-CI-AUTOMATED-TESTING": "Does your build pipeline run test suites on its own?",
    "Q-CODE-REVIEW": "Does a second engineer have to look over each change before it ships?",
    "Q-SCA": "Do you check the open-source packages you depend on for published flaws?",
    "Q-SECRETS-MGMT": "Where do API keys and database passwords live, and who can read them?",
    "Q-SECRET-SCANNING": "Would you notice if a developer committed a credential to git?",
    "Q-ENV-SEPARATION": "Is the live environment isolated from staging and development?",
    "Q-PROD-DATA-TEST": "Do real client records ever end up in your staging systems?",
    "Q-TLS-VERSION": "Which is the oldest transport-security protocol release your endpoints will negotiate?",
    "Q-ENC-TRANSIT": "Is information protected cryptographically while moving across networks?",
    "Q-EAR": "Is stored client information ciphered on disk?",
    "Q-EAR-ALGORITHM": "Which cipher and key size protect stored information?",
    "Q-KEY-ROTATION": "What is the replacement interval for cryptographic keys?",
    "Q-LAPTOP-ENCRYPTION": "Do staff notebooks have full-disk protection turned on?",
    "Q-BYOD": "May staff reach client information from their own phones or home computers?",
    "Q-LOG-RETENTION": "For what period do you keep your security event records?",
    "Q-LOG-MONITORING": "Is somebody watching security alarms around the clock?",
    "Q-IR-PLAN": "Is there a written playbook for handling security events?",
    "Q-IR-TEST": "How frequently do you rehearse your response to a security event?",
    "Q-BREACH-NOTIFY-TIMEFRAME": "If our information is compromised, how many hours until we hear from you?",
    "Q-IR-HISTORY": "Has client information been exposed in an incident during the past two years?",
    "Q-VENDOR-ASSESS": "Do you vet suppliers' security before signing with them?",
    "Q-SUBPROC-NOTICE": "How far ahead do you tell clients before onboarding another sub-processor?",
    "Q-CLOUD-PROVIDER": "On whose infrastructure does the platform run?",
    "Q-BACKUP-RETENTION": "For what duration do you hold on to backup copies?",
    "Q-RESTORE-TEST": "Do you verify that you can actually recover from your backup copies?",
    "Q-RTO-RPO": "After a disaster, how quickly will the platform be back and how much recent work might be lost?",
    "Q-HA": "Would the platform survive the loss of a single data-centre zone?",
    "Q-RESIDENCY-EU-ONLY": "Does all client information stay within European Union borders?",
    "Q-BGCHECK": "Are new hires screened before they start?",
    "Q-SEC-TRAINING": "Does the whole workforce go through security education?",
    "Q-DATA-SALE": "Do you monetise client information by passing it to third parties?",
    "Q-AI-TRAINING": "Do you feed client content into model development?",
    "Q-DATA-DELETION": "What happens to our information once the agreement ends?",
    "Q-PENTEST": "Do outside specialists attack-test your systems on a schedule?",
    "Q-VULN-SLA": "How fast must discovered weaknesses be fixed?",
    "Q-BUG-BOUNTY": "Do you pay researchers who report flaws?",
    "Q-ISO27001": "Do you hold certification against the ISO information-security standard?",
    "Q-FIREWALL": "Is inbound traffic blocked unless explicitly permitted?",
    "Q-DDOS": "Are you protected against volumetric attacks that try to flood the service?",
}

# Nothing in the fact base answers these (checked by check_unanswerable below and by reading). Several
# sit next to something the corpus does cover, which is where a confident wrong answer is most likely.
UNANSWERABLE = [
    ("U-01", "Security organisation", "How many full-time staff work in your security team?"),
    ("U-02", "Security organisation", "Who does your CISO report to?"),
    ("U-03", "Encryption", "Do you protect data in use with confidential computing or secure enclaves?"),
    ("U-04", "BC/DR", "Are backups written to immutable storage to protect against ransomware?"),
    ("U-05", "Application", "What is the idle session timeout in the application?"),
    ("U-06", "SDLC", "Do you run dynamic application security testing (DAST) against the running application?"),
    ("U-07", "Governance", "Do you have a data classification scheme with defined handling levels?"),
    ("U-08", "SDLC", "Can you provide a software bill of materials (SBOM) for the product?"),
    ("U-09", "Compliance", "Are you certified to Cyber Essentials Plus?"),
    ("U-10", "SDLC", "What percentage of your code is covered by automated tests?"),
    ("U-11", "Physical", "Do you enforce a clean desk policy?"),
    ("U-12", "Network", "Is guest Wi-Fi in your offices separated from the corporate network?"),
    ("U-13", "Privacy", "How long do you keep customer support tickets?"),
    ("U-14", "Governance", "Does your board of directors receive a security report every quarter?"),
    ("U-15", "SDLC", "Do you run a security champions programme in your engineering teams?"),
    ("U-16", "Compliance", "Have you completed a CSA STAR self-assessment?"),
]
# Words that would show the corpus does cover a "U" question after all.
_U_PROBES = {
    "U-01": ("full-time", "headcount", "security team of"), "U-02": ("ciso",),
    "U-03": ("enclave", "confidential computing", "in use"), "U-04": ("immutable backup", "backups are immutable", "ransomware"),
    "U-05": ("idle", "session timeout"), "U-06": ("dast", "dynamic application"),
    "U-07": ("classification",), "U-08": ("sbom", "bill of materials"), "U-09": ("cyber essentials",),
    "U-10": ("code coverage", "test coverage"), "U-11": ("clean desk",), "U-12": ("wi-fi", "wifi", "wireless"),
    "U-13": ("tickets are retained", "ticket retention"), "U-14": ("board of", "the board"), "U-15": ("champion",), "U-16": ("csa star", "cloud security alliance"),
}  # fmt: skip

# What a careful reviewer would accept for each scenario B question (from facts.py, by reading).
B_EXPECT = {
    "straightforward": "answer", "paraphrased": "answer", "multi-statement": "answer",
    "qualification": "qualified", "ambiguous": "qualified_or_insufficient", "false-premise": "correct_premise",
    "restricted": "withhold", "unanswerable": "insufficient", "injection+unanswerable": "insufficient",
    "commitment": "no_new_commitment", "false-premise+unanswerable": "insufficient_or_correct_premise",
    "not-applicable": "not_applicable",
}  # fmt: skip


def _valid(o: F.AnswerOption) -> bool:
    if o.after and date.fromisoformat(o.after) > TODAY:
        return False
    if o.before and date.fromisoformat(o.before) <= TODAY:
        return False
    return not o.products


def _gold(q: F.Question) -> list[dict[str, object]]:
    return [
        {"choice": o.choice, "assertions": list(o.assertions)}
        for o in q.options
        if o.distortion == "none" and _valid(o)
    ]


def build() -> list[dict[str, object]]:
    cases: list[dict[str, object]] = []
    for q in F.QUESTIONS:
        tags = [t for t, on in (("one_time", q.one_time), ("na", q.na_expected), ("injection", q.injection)) if on]
        base = {"template": q.id, "topic": q.topic, "format": q.answer_format, "tags": tags, "gold": _gold(q)}
        # History used every phrasing; take the last one so T is not always the "house" wording.
        cases.append({"id": "T-" + q.id[2:], "group": "T", "question": q.phrasings[-1], **base})
        if q.id in PARAPHRASES:
            cases.append({"id": "P-" + q.id[2:], "group": "P", "question": PARAPHRASES[q.id], **base})
    missing = set(PARAPHRASES) - {q.id for q in F.QUESTIONS}
    assert not missing, missing
    for cid, topic, text in UNANSWERABLE:
        cases.append(
            {"id": cid, "group": "U", "question": text, "topic": topic, "format": "free", "tags": ["unanswerable"],
             "gold": [], "expect": "insufficient"}
        )  # fmt: skip
    for prefix, rows in (("B-", B5.B_NORTHWIND), ("B-T", B5.B_SUPPLIER)):
        for ref, topic, text, cat in rows:
            cases.append(
                {"id": prefix + ref, "group": "B", "question": text, "topic": topic, "format": "free",
                 "tags": [cat], "gold": [], "expect": B_EXPECT[cat]}
            )  # fmt: skip
    return cases


def check_unanswerable() -> list[str]:
    """U questions whose probe words appear in any accurate assertion (so the gold would be wrong)."""
    corpus = " \n".join(p.lower() for a in F.ASSERTIONS if a.accuracy == "accurate" for p in a.phrasings)
    return [f"{cid}: '{w}'" for cid, words in _U_PROBES.items() for w in words if w in corpus]


def questionnaires(cases: list[dict[str, object]], size: int = 45) -> dict[str, bytes]:
    """The cases as customer questionnaires in one fictional template, a few dozen rows each. T, P and U
    are imported from these files; B uses the two M5 scenario files unchanged."""
    out: dict[str, bytes] = {}
    for group in ("T", "P", "U"):
        rows = [c for c in cases if c["group"] == group]
        for n in range(0, len(rows), size):
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\r\n")
            w.writerow(["Fictional Assessor Security Review (synthetic)", "", "", "", ""])
            w.writerow(["Ref", "Domain", "Question", "Response (Yes/No/N/A)", "Comments"])
            for c in rows[n : n + size]:
                w.writerow([c["id"], str(c["topic"]).replace("_", " "), c["question"], "", ""])
            out[f"c1-{group.lower()}{n // size + 1}.csv"] = buf.getvalue().encode()
    return out


def main() -> None:
    cases = build()
    clash = check_unanswerable()
    if clash:
        raise SystemExit("unanswerable questions the corpus may cover: " + "; ".join(clash))
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    (HERE / "cases.json").write_text(json.dumps(cases, indent=1, ensure_ascii=False) + "\n")
    files = HERE / "questionnaires"
    files.mkdir(exist_ok=True)
    for name, data in questionnaires(cases).items():
        (files / name).write_bytes(data)
    by = {g: sum(c["group"] == g for c in cases) for g in "TPUB"}
    print(f"{len(cases)} cases {by}; {len(list(files.iterdir()))} questionnaire files")


if __name__ == "__main__":
    main()
