"""Generate the CSV fixture corpus (11 §10). Deterministic: re-running produces identical bytes.

    uv run python tests/fixtures/csv/generate.py

All content is synthetic. Platform names are fictional and imply no compatibility with any real product.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

HERE = Path(__file__).parent
CORPUS = HERE / "corpus"
TEMPLATES = HERE / "templates"
MALFORMED = HERE / "malformed"

TOPICS = [
    (
        "Access control",
        [
            "multi-factor authentication",
            "privileged access reviews",
            "single sign-on",
            "role-based access",
            "password policy",
            "service account management",
        ],
    ),
    (
        "Data protection",
        [
            "encryption at rest",
            "encryption in transit",
            "key management",
            "data retention",
            "data classification",
            "secure deletion",
        ],
    ),
    (
        "Infrastructure",
        [
            "network segmentation",
            "vulnerability scanning",
            "patch management",
            "endpoint protection",
            "hardening baselines",
            "container security",
        ],
    ),
    (
        "Application security",
        [
            "secure SDLC",
            "code review",
            "dependency scanning",
            "penetration testing",
            "secrets management",
            "threat modeling",
        ],
    ),
    (
        "Incident response",
        [
            "incident response plan",
            "breach notification",
            "forensic readiness",
            "on-call escalation",
            "post-incident review",
            "tabletop exercises",
        ],
    ),
    (
        "Business continuity",
        [
            "backup testing",
            "disaster recovery",
            "RTO and RPO targets",
            "geographic redundancy",
            "continuity planning",
            "capacity management",
        ],
    ),
    (
        "Compliance",
        [
            "SOC 2 Type II",
            "ISO 27001 certification",
            "GDPR processing records",
            "subprocessor management",
            "internal audit",
            "policy review cadence",
        ],
    ),
    (
        "Personnel security",
        [
            "background checks",
            "security awareness training",
            "acceptable use policy",
            "offboarding",
            "confidentiality agreements",
            "phishing simulations",
        ],
    ),
]
STEMS = [
    "Do you have a documented policy covering {t}?",
    "Is {t} enforced for all production systems?",
    "Describe your approach to {t}.",
    "How often is {t} reviewed, and by whom?",
    "Please provide evidence of {t}.",
    "Are exceptions to {t} tracked and approved?",
    "Does {t} apply to third parties with access to customer data?",
    "What tooling supports {t}?",
]


def questions(n: int, seed: int) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        section, topics = TOPICS[(i * len(TOPICS)) // n]
        stem = STEMS[rng.randrange(len(STEMS))]
        out.append((section, stem.format(t=rng.choice(topics))))
    return out


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def q(s: str) -> str:
    return '"' + s.replace('"', '""') + '"'


def corpus() -> dict[str, dict[str, object]]:
    m: dict[str, dict[str, object]] = {}

    def add(name: str, data: bytes, **meta: object) -> None:
        write(CORPUS / name, data)
        m[name] = meta

    base = 'ID,Question,Response,Comments\r\n1,Do you encrypt data at rest?,,\r\n2,"Is MFA enforced, for all users?",,\r\n'
    add("utf8.csv", base.encode("utf-8"), encoding="utf-8", delimiter=",")
    add("utf8-bom.csv", b"\xef\xbb\xbf" + base.encode("utf-8"), encoding="utf-8", delimiter=",", bom=True)
    add("utf16le-bom.csv", b"\xff\xfe" + base.encode("utf-16-le"), encoding="utf-16-le", delimiter=",")
    add("utf16be-bom.csv", b"\xfe\xff" + base.encode("utf-16-be"), encoding="utf-16-be", delimiter=",")
    add(
        "cp1252.csv",
        "ID,Question,Response,Comments\r\n1,Café data – résumé “quoted”,,\r\n2,Price €5,,\r\n".encode(
            "cp1252"
        ),
        encoding="cp1252",
        delimiter=",",
        needs_confirmation=True,
    )
    for name, d in (("semicolon", ";"), ("tab", "\t"), ("pipe", "|")):
        text = base.replace(",", d).replace(
            f'"Is MFA enforced{d} for all users?"', '"Is MFA enforced, for all users?"'
        )
        add(f"{name}.csv", text.encode(), encoding="utf-8", delimiter=d)
    lf = base.replace("\r\n", "\n")
    add("lf.csv", lf.encode(), encoding="utf-8", delimiter=",")
    add("cr.csv", base.replace("\r\n", "\r").encode(), encoding="utf-8", delimiter=",")
    add(
        "mixed-terminators.csv",
        b"ID,Question,Response,Comments\r\n1,First?,,\n2,Second?,,\r3,Third?,,\r\n",
        encoding="utf-8",
        delimiter=",",
    )
    add("no-trailing-newline.csv", base.rstrip("\r\n").encode(), encoding="utf-8", delimiter=",")
    add(
        "multiline.csv",
        b'ID,Question,Response,Comments\r\n1,"Line one\nline two",,"Existing\nmultiline"\r\n'
        b'2,"CRLF\r\ninside",,\r\n',
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "quotes-delims.csv",
        b'ID,Question,Response,Comments\n1,"She said ""yes"", then ""no""",,\n2,"a,b;c|d\tE",,\n3,5" screen,,\n',
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "unicode.csv",
        "ID,Question,Response,Comments\n1,Emoji 🔐 and 中文 and עברית (RTL)?,,\n2,Ünïcödé — test,,\n".encode(),
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "utf16-astral.csv",
        b"\xff\xfe" + "ID,Question,Response,Comments\r\n1,Surrogate 😀 pair 𝔘?,,\r\n".encode("utf-16-le"),
        encoding="utf-16-le",
        delimiter=",",
    )
    add(
        "preamble.csv",
        b"Fictional Vendor Questionnaire v2\r\nComplete all rows\r\n\r\nID,Question,Response,Comments\r\n"
        b"1,Do you encrypt data at rest?,,\r\n",
        encoding="utf-8",
        delimiter=",",
        header_row=3,
    )
    add(
        "sections-blanks.csv",
        b"ID,Question,Response,Comments\n1. Access,,,\n1.1,Is MFA enforced?,,\n,,,\n\n2. Data,,,\n2.1,Encrypted?,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "ragged.csv",
        b"ID,Question,Response,Comments\n1,Short row?\n2,Long row?,,,extra,cells\n3,Normal?,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "duplicate-ids.csv",
        b"ID,Question,Response,Comments\n1,Same wording?,,\n1,Same wording?,,\n,No id here?,,\n2,Other?,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "duplicate-headers.csv",
        b"ID,Question,Comments,Response,Comments\n1,Q?,customer note,,\n2,Q2?,,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "trailing-empty.csv",
        b"ID,Question,Response,Comments,,\n1,Q?,,,,\n2,Q2?,Yes,,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "response-only.csv",
        b"Ref,Requirement,Answer\nA-01,Describe your SDLC.,\nA-02,Describe backups.,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "per-row-allowed.csv",
        b"ID,Question,Options,Response,Comments\n1,MFA?,Yes|No|Partial,,\n2,Region?,EU;US;Other,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "header-annotation.csv",
        b"ID,Question,Response (Yes/No/N/A),Comments\n1,MFA?,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "leading-zeros.csv",
        b"ID,Question,Response,Comments\n007,Leading zero id?,,\n1E5,Scientific-looking id?,,\n2024-01-02,Date id?,,\n"
        b"0012.50,Decimal id?,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "formula-metadata.csv",
        b'ID,Question,Response,Comments\n=HYPERLINK("x"),Customer formula id?,,\n+A1,Another?,,\n-cmd|calc,Third?,,\n',
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "prefilled.csv",
        b"ID,Question,Response,Comments\n1,MFA?,Yes,Enforced via SSO\n2,Backups?,No,\n3,DR?,,\n",
        encoding="utf-8",
        delimiter=",",
    )
    add(
        "quoted-everything.csv",
        b'"ID","Question","Response","Comments"\r\n"1","Encrypted?","",""\r\n"2","MFA?","",""\r\n',
        encoding="utf-8",
        delimiter=",",
    )
    return m


def malformed() -> dict[str, str]:
    m = {}

    def add(name: str, data: bytes, code: str) -> None:
        write(MALFORMED / name, data)
        m[name] = code

    add("unterminated-quote.csv", b'ID,Question\n1,"never closed\n2,next\n', "unterminated_quote")
    add("nul-byte.csv", b"ID,Question\n1,has\x00nul\n", "nul_byte")
    add("backslash-escape.csv", b'ID,Question\n1,"say \\"hi\\" now"\n', "backslash_escape")
    add("invalid-utf8-and-cp1252.csv", b"ID,Question\n1,bad \x81 byte\n", "unsupported_encoding")
    add("bomless-utf16.csv", "ID,Question\n1,Encrypted?\n".encode("utf-16-le"), "bomless_utf16")
    add("text-after-quote.csv", b'ID,Question\n1,"quoted"trailing\n', "text_after_closing_quote")
    add("utf32.csv", b"\xff\xfe\x00\x00" + "ID\n".encode("utf-32-le"), "unsupported_encoding")
    add("empty.csv", b"", "empty_file")
    add(
        "invalid-utf16.csv",
        b"\xff\xfe" + "ID,Q\n".encode("utf-16-le") + b"\x00\xd8\x41\x00",
        "invalid_encoding",
    )
    return m


def kestrel(n: int = 320) -> bytes:
    """Kestrel Assurance (fictional): preamble, section rows, Yes/No/N/A annotation, UTF-8 BOM, CRLF."""
    rows = [
        "Kestrel Assurance — Vendor Security Review,,,,",
        "Template version 4.2. Do not change column order.,,,,",
        ",,,,",
        "Ref,Domain,Question,Response (Yes/No/N/A),Comments",
    ]
    last = None
    for i, (section, text) in enumerate(questions(n, 1), start=1):
        if section != last:
            rows.append(f"{q(section.upper())},,,,")
            last = section
        rows.append(f"KA-{i:04d},{q(section)},{q(text)},,")
    return b"\xef\xbb\xbf" + ("\r\n".join(rows) + "\r\n").encode("utf-8")


def larkspur(n: int = 150) -> bytes:
    """Larkspur TPRM (fictional): semicolon, Windows-1252, mandatory flag, LF, smart quotes."""
    rows = ["Control ID;Control;Question;Answer;Justification;Mandatory"]
    for i, (section, text) in enumerate(questions(n, 2), start=1):
        text = text.replace("Describe", "Décrivez — describe").replace("?", "?") if i % 7 == 0 else text
        rows.append(
            f"LK.{i:03d};{section};{q('“' + text + '”') if i % 5 == 0 else text};;;{'Yes' if i % 3 else 'No'}"
        )
    return ("\n".join(rows) + "\n").encode("cp1252")


def meridian(n: int = 1200) -> bytes:
    """Meridian Vendor Review (fictional): tab-delimited UTF-16 LE with BOM, per-row options, guidance."""
    rows = ["#\tCategory\tRequirement\tOptions\tVendor Response\tEvidence / Notes\tGuidance"]
    opts = ["Yes|No|Partial", "Yes|No", "Implemented|Planned|Not planned"]
    for i, (section, text) in enumerate(questions(n, 3), start=1):
        g = "Attach a policy excerpt if available." if i % 4 == 0 else ""
        rows.append(f"{i}\t{section}\t{text}\t{opts[i % 3]}\t\t\t{g}")
    return b"\xff\xfe" + ("\r\n".join(rows) + "\r\n").encode("utf-16-le")


def quillon(n: int = 85) -> bytes:
    """Quillon Security Survey (fictional): free-text response only, duplicate IDs and wording, multiline,
    LF, no trailing newline."""
    rows = ["Item,Question text,Your answer"]
    qs = questions(n, 4)
    for i, (_section, text) in enumerate(qs, start=1):
        ident = f"Q{(i if i % 10 else i - 1):03d}"  # every tenth id repeats the previous one
        if i % 9 == 0:
            text = qs[0][1]  # duplicate wording
        if i % 6 == 0:
            text = text + "\nInclude scope and exceptions."
        rows.append(f"{ident},{q(text)},")
    return "\n".join(rows).encode("utf-8")


def tamarack(n: int = 2400) -> bytes:
    """Tamarack Supplier Assessment (fictional): pipe-delimited, duplicate 'Comments' headers, prefilled
    responses, formula-like customer metadata, blank and ragged rows, mixed terminators."""
    rows = ["Seq|Area|Question|Comments|Response|Comments|Internal Ref"]
    terms = []
    for i, (section, text) in enumerate(questions(n, 5), start=1):
        cust = "=See appendix" if i % 97 == 0 else ("Customer note" if i % 13 == 0 else "")
        resp = "Yes" if i % 11 == 0 else ""
        vend = "Covered by policy SEC-12" if i % 22 == 0 else ""
        rows.append(f"{i:05d}|{section}|{text}|{cust}|{resp}|{vend}|T-{i}")
        if i % 200 == 0:
            rows.append("||||||")
        if i % 450 == 0:
            rows.append(f"{i:05d}b|{section}|Short ragged row?")
    out = [rows[0]]
    for j, r in enumerate(rows[1:], start=1):
        out.append(r)
        terms.append("\n" if j % 50 == 0 else "\r\n")
    data = out[0] + "\r\n" + "".join(r + t for r, t in zip(out[1:], terms, strict=True))
    return data.encode("utf-8")


TEMPLATE_META = {
    "kestrel-assurance.csv": {"builder": kestrel, "encoding": "utf-8", "delimiter": ",", "header_row": 3},
    "larkspur-tprm.csv": {"builder": larkspur, "encoding": "cp1252", "delimiter": ";", "header_row": 0},
    "meridian-vendor-review.csv": {
        "builder": meridian,
        "encoding": "utf-16-le",
        "delimiter": "\t",
        "header_row": 0,
    },
    "quillon-security-survey.csv": {
        "builder": quillon,
        "encoding": "utf-8",
        "delimiter": ",",
        "header_row": 0,
    },
    "tamarack-supplier-assessment.csv": {
        "builder": tamarack,
        "encoding": "utf-8",
        "delimiter": "|",
        "header_row": 0,
    },
}


def main() -> None:
    manifest = {"corpus": corpus(), "malformed": malformed(), "templates": {}}
    for name, meta in TEMPLATE_META.items():
        write(TEMPLATES / name, meta["builder"]())  # type: ignore[operator]
        manifest["templates"][name] = {k: v for k, v in meta.items() if k != "builder"}  # type: ignore[index]
    (HERE / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
