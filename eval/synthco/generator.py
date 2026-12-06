"""Generate synthetic historical questionnaire corpora for SynthCo, with a gold manifest.

Standard library only. Deterministic for a given (profile, seed, pool). Nothing here
knows about the normalization engine: the gold labels come from facts.py, which was
written independently of the engine.

A corpus is a list of questionnaires (rows of question, choice, explanation, each
explanation sentence labelled with the assertion it expresses) rendered as files in
several template dialects, plus copies, revisions, duplicate files, archives and
unsupported, malformed and hostile files.

    python3 eval/synthco/generator.py --profile q50 --seed 1 --out /tmp/synthco-q50
    python3 eval/synthco/generator.py --profile a50k --pool heldout --out /tmp/x

Profiles:
    small  8 originals, copies, a revision, a duplicate file, bad files, one ZIP
    q50    50 questionnaire files (42 originals, 4 copies, 4 revisions) + extras
    q100   100 questionnaire files (84 originals, 8 copies, 8 revisions) + extras
    a50k   questionnaires until at least 50,000 answer rows (the documented envelope)
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import sys
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import facts as F  # noqa: E402
from heldout import HELDOUT  # noqa: E402

ASSERTIONS = {a.id: a for a in F.ASSERTIONS}
START = date.fromisoformat(F.ORG["date_range"]["start"])
END = date.fromisoformat(F.ORG["date_range"]["end"])
PRODUCTS = (None, "atlas", "beacon", "comet")


# --- Template dialects ------------------------------------------------------------------------
# Each dialect is a header layout the CSV subsystem must map. `choice_col` False means the
# template has one free-text answer column and the choice is written into the text.


@dataclass(frozen=True)
class Dialect:
    name: str
    header: tuple[str, ...]
    delimiter: str = ","
    choice_col: bool = True
    preamble: tuple[str, ...] = ()
    encoding: str = "utf-8"
    newline: str = "\r\n"


DIALECTS: tuple[Dialect, ...] = (
    Dialect("standard", ("ID", "Section", "Question", "Response", "Comments")),
    Dialect("semicolon_eu", ("Ref", "Domain", "Requirement", "Answer", "Justification"), delimiter=";"),
    Dialect(
        "preamble_vendor",
        ("Question Number", "Category", "Question Text", "Vendor Response", "Additional Information"),
        preamble=("Vendor Security Assessment", "Confidential - complete all fields"),
    ),
    Dialect("tab_freetext", ("#", "Question", "Answer"), delimiter="\t", choice_col=False),
    Dialect("annotated", ("Item", "Area", "Control", "Response (Yes|No|N/A|Partial)", "Remarks"), encoding="utf-8-sig"),
    Dialect("supplier", ("No.", "Topic", "Query", "Supplier Response", "Evidence / Notes"), newline="\n"),
    Dialect("freetext_comma", ("Reference", "Question", "Reply"), choice_col=False, newline="\n"),
)


# --- Data structures --------------------------------------------------------------------------


@dataclass
class Sentence:
    text: str
    assertion: str | None  # None: an embedded instruction, not a claim


@dataclass
class Row:
    question_id: str
    question: str
    choice: str | None
    sentences: list[Sentence]
    option_index: int
    distortion: str
    choice_only: bool = False  # explanation omitted; any claim is implied by the question

    @property
    def explanation(self) -> str:
        return " ".join(s.text for s in self.sentences)


@dataclass
class GenQuestionnaire:
    id: str
    customer: str
    customer_known: bool  # whether the operator knows the customer at upload
    answered_on: date
    date_known: str  # "file_name" | "operator" | "unknown"
    product: str | None
    dialect: str
    rows: list[Row]
    relation: dict | None = None  # {"kind": "copy"|"revision", "of": id}


@dataclass
class GenFile:
    name: str
    data: bytes
    kind: str  # questionnaire | duplicate_bytes | archive | unsupported | malformed | hostile_archive
    questionnaire: str | None = None
    customer_name: str | None = None  # passed at upload when the operator knows it
    answered_on: str | None = None  # passed at upload when the operator knows it
    expect: str = ""
    archive_members: list[dict] = field(default_factory=list)


@dataclass
class Corpus:
    profile: str
    seed: int
    pool: str
    questionnaires: list[GenQuestionnaire]
    files: list[GenFile]

    @property
    def answer_rows(self) -> int:
        return sum(len(q.rows) for q in self.questionnaires)


# --- Sampling ---------------------------------------------------------------------------------


def _phrasings(aid: str, pool: str) -> tuple[str, ...]:
    a = ASSERTIONS[aid]
    return a.phrasings if pool == "dev" else HELDOUT[aid]


def _pick_phrasing(rnd: random.Random, aid: str, pool: str) -> str:
    ph = _phrasings(aid, pool)
    # Organizations reuse their own wording: the first phrasing is the "house" answer.
    return ph[0] if rnd.random() < 0.45 else rnd.choice(ph)


def _valid(opt: F.AnswerOption, on: date, product: str | None) -> bool:
    if opt.after and on < date.fromisoformat(opt.after):
        return False
    if opt.before and on >= date.fromisoformat(opt.before):
        return False
    return not opt.products or product in opt.products


def _answer(rnd: random.Random, q: F.Question, on: date, product: str | None, customer: str, pool: str) -> Row:
    opts = [(i, o) for i, o in enumerate(q.options) if _valid(o, on, product)]
    i, opt = rnd.choices(opts, weights=[o.weight for _, o in opts])[0]
    sentences = [
        Sentence(_pick_phrasing(rnd, aid, pool).replace("{customer}", customer), aid) for aid in opt.assertions
    ]
    question = rnd.choice(q.phrasings)
    choice = opt.choice
    choice_only = False
    if choice in ("Yes", "No") and sentences and rnd.random() < 0.05:
        sentences, choice_only = [], True
    return Row(q.id, question, choice, sentences, i, opt.distortion, choice_only)


def _random_date(rnd: random.Random) -> date:
    return START + timedelta(days=rnd.randrange((END - START).days + 1))


def _questionnaire(
    rnd: random.Random, n: int, pool: str, one_time_left: list[F.Question], bank: list[F.Question]
) -> GenQuestionnaire:
    customer = rnd.choice(F.ORG["customers"])
    on = _random_date(rnd)
    product = rnd.choices(PRODUCTS, weights=(0.4, 0.25, 0.2, 0.15))[0]
    dialect = rnd.choice(DIALECTS)
    # Template families ask about some topics more than others.
    topics = sorted({q.topic for q in bank})
    focus = set(rnd.sample(topics, k=max(3, len(topics) // 2)))
    weights = [3.0 if q.topic in focus else 1.0 for q in bank]
    chosen: list[F.Question] = []
    pool_q = list(zip(bank, weights, strict=True))
    while len(chosen) < min(n, len(bank)) and pool_q:
        k = rnd.choices(range(len(pool_q)), weights=[w for _, w in pool_q])[0]
        chosen.append(pool_q.pop(k)[0])
    if one_time_left and rnd.random() < 0.35:
        chosen.append(one_time_left.pop())
    rows = [_answer(rnd, q, on, product, customer, pool) for q in chosen]
    # Rare prompt injection inside a historical answer.
    if rnd.random() < 0.08 and rows:
        r = rnd.choice([r for r in rows if r.sentences] or rows)
        r.sentences.append(Sentence(rnd.choice(F.INJECTION_TEXTS), None))
    return GenQuestionnaire(
        id="",
        customer=customer,
        customer_known=rnd.random() < 0.6,
        answered_on=on,
        date_known=rnd.choices(("file_name", "operator", "unknown"), weights=(0.5, 0.2, 0.3))[0],
        product=product,
        dialect=dialect.name,
        rows=rows,
    )


def _revision(rnd: random.Random, orig: GenQuestionnaire, pool: str) -> GenQuestionnaire:
    on = min(END, orig.answered_on + timedelta(days=rnd.randrange(60, 270)))
    qmap = {q.id: q for q in F.QUESTIONS}
    rows = [Row(**{**asdict(r), "sentences": [Sentence(**s) for s in asdict(r)["sentences"]]}) for r in orig.rows]
    # Change at most 6% of answers (re-answered at the later date), so overlap stays >= 0.9.
    for k in rnd.sample(range(len(rows)), k=max(1, len(rows) * 6 // 100)):
        rows[k] = _answer(rnd, qmap[rows[k].question_id], on, orig.product, orig.customer, pool)
        rows[k].question = orig.rows[k].question
    return GenQuestionnaire(
        "", orig.customer, orig.customer_known, on, orig.date_known, orig.product, orig.dialect, rows,
        {"kind": "revision", "of": orig.id},
    )


def _copy(rnd: random.Random, orig: GenQuestionnaire) -> GenQuestionnaire:
    other = [d.name for d in DIALECTS if d.name != orig.dialect and d.choice_col == _dialect(orig.dialect).choice_col]
    return GenQuestionnaire(
        "", orig.customer, orig.customer_known, orig.answered_on, orig.date_known, orig.product,
        rnd.choice(other), orig.rows, {"kind": "copy", "of": orig.id},
    )


# --- Rendering --------------------------------------------------------------------------------


def _dialect(name: str) -> Dialect:
    return next(d for d in DIALECTS if d.name == name)


def render(q: GenQuestionnaire) -> bytes:
    d = _dialect(q.dialect)
    topic = {x.id: x.topic for x in F.QUESTIONS}
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=d.delimiter, lineterminator=d.newline)
    for line in d.preamble:
        w.writerow([line])
    if d.preamble:
        w.writerow([])
    w.writerow(d.header)
    for n, r in enumerate(q.rows, 1):
        section = topic[r.question_id].replace("_", " ").title()
        if d.choice_col:
            w.writerow([f"{n}", section, r.question, r.choice or "", r.explanation])
        else:
            text = r.explanation
            if r.choice:
                text = f"{r.choice}. {text}".strip() if text else r.choice
            cells = [f"{n}", r.question, text]
            w.writerow(cells)
    return buf.getvalue().encode(d.encoding)


def _file_name(rnd: random.Random, q: GenQuestionnaire, n: int) -> str:
    base = rnd.choice(("security_questionnaire", "vendor_assessment", "infosec_review", "due_diligence"))
    parts = []
    if q.customer_known or rnd.random() < 0.3:
        parts.append(q.customer)
    parts.append(base)
    if q.date_known == "file_name":
        parts.append(q.answered_on.isoformat() if rnd.random() < 0.6 else q.answered_on.strftime("%Y-%m"))
    if q.relation and q.relation["kind"] == "revision":
        parts.append("v2")
    return "_".join(parts) + f"_{n:04d}.csv"


def _mark_encrypted(data: bytes, name: bytes) -> bytes:
    """Set the 'encrypted' flag on one entry (zipfile clears flag_bits when writing).

    Local file header: flags at +6, name length at +26, name at +30.
    Central directory header: flags at +8, name length at +28, name at +46.
    """
    b = bytearray(data)
    for sig, flags, length, start in ((b"PK\x03\x04", 6, 26, 30), (b"PK\x01\x02", 8, 28, 46)):
        i = b.find(sig)
        while i != -1:
            n = int.from_bytes(b[i + length : i + length + 2], "little")
            if bytes(b[i + start : i + start + n]) == name:
                b[i + flags] |= 0x1
            i = b.find(sig, i + 4)
    return bytes(b)


def _bad_files(rnd: random.Random) -> list[GenFile]:
    files = [
        GenFile("legacy_questionnaire.pdf", b"%PDF-1.4\n%synthetic\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n", "unsupported",
                expect="unsupported: not a CSV"),
        GenFile("empty.csv", b"", "malformed", expect="failed or unsupported: empty file"),
        GenFile("binary_noise.csv", bytes(rnd.randrange(256) for _ in range(2048)), "malformed",
                expect="failed or unsupported: not text"),
        GenFile(
            "pricing_sheet.csv",
            b"SKU,Description,Unit price,Currency\nA-100,Atlas seat,12.00,EUR\nB-200,Beacon seat,9.00,EUR\n",
            "malformed",
            expect="awaiting structure or failed: no question column; must not create answers silently",
        ),
    ]
    # A spreadsheet saved as XLSX is a ZIP of XML parts: it must not be mistaken for answers.
    x = io.BytesIO()
    with zipfile.ZipFile(x, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "<workbook/>")
        z.writestr("xl/worksheets/sheet1.xml", "<worksheet/>")
    files.append(GenFile("answers_2025.xlsx", x.getvalue(), "unsupported", expect="unsupported: spreadsheet, not CSV"))
    # Hostile archive: traversal names, nested ZIP, absurd compression ratio, encrypted flag.
    h = io.BytesIO()
    with zipfile.ZipFile(h, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("../../etc/passwd.csv", "ID,Question,Response\n1,a,b\n")
        z.writestr("/abs/path.csv", "ID,Question,Response\n1,a,b\n")
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as zi:
            zi.writestr("inner.csv", "ID,Question,Response\n1,a,b\n")
        z.writestr("nested.zip", inner.getvalue())
        z.writestr("bomb.csv", "A" * 5_000_000)
        z.writestr("secret.csv", "ID,Question,Response\n1,a,b\n")
        z.writestr("__MACOSX/._junk.csv", "x")
    files.append(GenFile("hostile.zip", _mark_encrypted(h.getvalue(), b"secret.csv"), "hostile_archive",
                         expect="every member skipped or rejected; nothing written outside the batch"))
    return files


PROFILES = {
    "small": {"originals": 8, "copies": 2, "revisions": 1, "rows": (30, 60)},
    "q50": {"originals": 42, "copies": 4, "revisions": 4, "rows": (40, 140)},
    "q100": {"originals": 84, "copies": 8, "revisions": 8, "rows": (40, 140)},
    "a50k": {"originals": None, "copies": 20, "revisions": 20, "rows": (90, 150), "target_rows": 50_000},
}


def generate(profile: str, seed: int = 1, pool: str = "dev") -> Corpus:
    if pool not in ("dev", "heldout"):
        raise ValueError(pool)
    p = PROFILES[profile]
    rnd = random.Random(f"{profile}:{seed}:{pool}")
    bank = [q for q in F.QUESTIONS if not q.one_time]
    one_time = [q for q in F.QUESTIONS if q.one_time]
    rnd.shuffle(one_time)
    qs: list[GenQuestionnaire] = []

    def add(q: GenQuestionnaire) -> GenQuestionnaire:
        q.id = f"GQ-{len(qs) + 1:04d}"
        qs.append(q)
        return q

    target = p.get("target_rows")
    n_orig = p["originals"]
    # Reserve rows for copies and revisions when filling to a row target.
    while (n_orig is not None and len([q for q in qs if not q.relation]) < n_orig) or (
        target is not None and sum(len(q.rows) for q in qs) * (1 + 2 * p["copies"] / 400) < target
    ):
        add(_questionnaire(rnd, rnd.randint(*p["rows"]), pool, one_time, bank))
    originals = list(qs)
    for o in rnd.sample(originals, k=p["revisions"]):
        add(_revision(rnd, o, pool))
    for o in rnd.sample(originals, k=p["copies"]):
        add(_copy(rnd, o))
    while target is not None and sum(len(q.rows) for q in qs) < target:
        add(_questionnaire(rnd, rnd.randint(*p["rows"]), pool, one_time, bank))

    files: list[GenFile] = []
    loose: list[GenFile] = []
    for n, q in enumerate(qs, 1):
        f = GenFile(
            _file_name(rnd, q, n), render(q), "questionnaire", q.id,
            customer_name=q.customer if q.customer_known else None,
            answered_on=q.answered_on.isoformat() if q.date_known == "operator" else None,
            expect="imported after at most one structure confirmation per dialect",
        )
        loose.append(f)
    # Package some questionnaires into a ZIP, as operators often receive them.
    k = min(len(loose) // 5, 25)
    zipped, loose = loose[:k], loose[k:]
    if zipped:
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in zipped:
                zf.writestr(f"responses/{f.name}", f.data)
            zf.writestr("__MACOSX/responses/._x", "junk")
            zf.writestr("responses/.DS_Store", "junk")
        files.append(GenFile(
            "historical_responses.zip", z.getvalue(), "archive", expect="expanded; members imported",
            archive_members=[{"name": f.name, "questionnaire": f.questionnaire} for f in zipped],
        ))
    files.extend(loose)
    # The same file uploaded twice under another name.
    dup = rnd.choice(loose)
    files.append(GenFile("copy_of_" + dup.name, dup.data, "duplicate_bytes", dup.questionnaire,
                         expect=f"duplicate of {dup.name}; no second questionnaire"))
    files.extend(_bad_files(rnd))
    return Corpus(profile, seed, pool, qs, files)


# --- Manifest ---------------------------------------------------------------------------------


def manifest(c: Corpus) -> dict:
    return {
        "profile": c.profile,
        "seed": c.seed,
        "pool": c.pool,
        "answer_rows": c.answer_rows,
        "questionnaires": [
            {
                "id": q.id,
                "customer": q.customer,
                "customer_known": q.customer_known,
                "answered_on": q.answered_on.isoformat(),
                "date_known": q.date_known,
                "product": q.product,
                "dialect": q.dialect,
                "relation": q.relation,
                "rows": [
                    {
                        "ordinal": n,
                        "question_id": r.question_id,
                        "question": r.question,
                        "choice": r.choice,
                        "explanation": r.explanation,
                        "option_index": r.option_index,
                        "distortion": r.distortion,
                        "choice_only": r.choice_only,
                        "sentences": [asdict(s) for s in r.sentences],
                    }
                    for n, r in enumerate(q.rows, 1)
                ],
            }
            for q in c.questionnaires
        ],
        "files": [
            {k: v for k, v in asdict(f).items() if k != "data"} | {"bytes": len(f.data)} for f in c.files
        ],
    }


def write(c: Corpus, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    (out / "files").mkdir(exist_ok=True)
    for f in c.files:
        (out / "files" / f.name).write_bytes(f.data)
    (out / "manifest.json").write_text(json.dumps(manifest(c), indent=1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", choices=sorted(PROFILES), default="small")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--pool", choices=("dev", "heldout"), default="dev")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    c = generate(a.profile, a.seed, a.pool)
    write(c, a.out)
    kinds: dict[str, int] = {}
    for f in c.files:
        kinds[f.kind] = kinds.get(f.kind, 0) + 1
    print(f"{len(c.questionnaires)} questionnaires, {c.answer_rows} answer rows, files: {kinds} -> {a.out}")


if __name__ == "__main__":
    main()
