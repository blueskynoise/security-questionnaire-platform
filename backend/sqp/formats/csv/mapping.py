"""Template discovery: header row, column roles, fingerprints and constraints (11 §4).

Columns are identified by index, never by name, so duplicate header names are fine.
Constraints come only from the template (per-row columns, unambiguous header annotations the operator
confirms) or explicit configuration. Values seen in existing responses are hints, never constraints.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from typing import Any

from sqp.core.format_port import ColumnProposal, MappingProposal
from sqp.formats.csv.tokenizer import Record

HEADER_SCAN = 10
CONFIDENCE_THRESHOLD = 0.6

# Keyword sets per role. Exact (whole-header) matches score 1.0; word matches 0.75.
KEYWORDS: dict[str, tuple[str, ...]] = {
    "question_id": (
        "id",
        "ref",
        "reference",
        "#",
        "no",
        "no.",
        "number",
        "question id",
        "control id",
        "item",
    ),
    "question_text": (
        "question",
        "requirement",
        "control",
        "query",
        "question text",
        "description of control",
    ),
    "response": ("response", "answer", "vendor response", "reply", "supplier response", "status"),
    "explanation": (
        "comment",
        "comments",
        "explanation",
        "justification",
        "notes",
        "remarks",
        "details",
        "evidence",
        "additional information",
    ),
    "section": ("section", "domain", "category", "area", "topic", "chapter"),
    "allowed_values": ("options", "allowed values", "choices", "valid responses", "response options"),
    "required": ("required", "mandatory"),
    "guidance": ("guidance", "help", "instructions", "hint", "help text"),
}
# Words that only make a role more likely when nothing better matches.
_WORD_RE = re.compile(r"[a-z#]+")
ANNOTATION_RE = re.compile(r"^(?P<label>.*?)\s*[(\[](?P<opts>[^()\[\]]+)[)\]]\s*$")
ALLOWED_SEPARATORS = ("|", ";", "/", ",")
TRUTHY = frozenset({"yes", "y", "true", "required", "mandatory", "1", "x", "r", "m"})
# Short answers a questionnaire offers as choices. Used only to recognize a column from its values when its
# header says nothing; never as a constraint.
CHOICE_WORDS = frozenset(
    {
        "yes", "no", "y", "n", "n/a", "na", "not applicable", "partial", "partially", "true", "false",
        "compliant", "non-compliant", "not compliant", "planned", "in progress", "implemented",
        "not implemented", "unknown", "tbd",
    }
)  # fmt: skip
# Confidence given to a role read from a column's values rather than its header (just above the threshold:
# values agree strongly, but the operator never named the column).
VALUE_CONFIDENCE = 0.7


def _norm(label: str) -> str:
    return " ".join(label.strip().lower().replace("_", " ").split())


def score_label(label: str) -> tuple[str | None, float]:
    """Best role for a header label by keyword, with a confidence."""
    n = _norm(label)
    base = ANNOTATION_RE.match(n)
    if base and base.group("label"):
        n = base.group("label").strip()
    if not n:
        return None, 0.0
    for role, words in KEYWORDS.items():
        if n in words:
            return role, 1.0
    label_words = set(_WORD_RE.findall(n))
    best: tuple[str | None, float] = (None, 0.0)
    for role, kws in KEYWORDS.items():
        for kw in kws:
            kw_words = set(_WORD_RE.findall(kw))
            if kw_words and kw_words <= label_words:
                score = 0.75 if len(kw_words) > 1 or len(label_words) <= 3 else 0.6
                if score > best[1]:
                    best = (role, score)
    return best


def detect_header_row(records: list[Record]) -> tuple[int, float]:
    """Score the first rows by keyword hits; the earliest best row wins."""
    best_row, best_score = 0, -1.0
    for r in records[:HEADER_SCAN]:
        non_empty = [f.value for f in r.fields if f.value.strip()]
        if len(non_empty) < 2:
            continue
        hits = sum(score_label(v)[1] for v in non_empty)
        roles = {score_label(v)[0] for v in non_empty} - {None}
        score = (
            hits
            + (2.0 if "question_text" in roles else 0)
            + (1.5 if roles & {"response", "explanation"} else 0)
        )
        if score > best_score:
            best_row, best_score = r.ordinal, score
    if best_score <= 0:
        first = next((r.ordinal for r in records if not r.is_blank()), 0)
        return first, 0.2
    return best_row, min(1.0, best_score / 6.0)


def fingerprint(delimiter: str, header_row: int, header: tuple[str, ...]) -> str:
    """Hash of adapter kind, delimiter, header row index and exact header cells in order (11 §4.3)."""
    payload = json.dumps(
        ["csv", delimiter, header_row, list(header)], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parse_annotation(label: str) -> list[str] | None:
    """`Response (Yes/No/N/A)` -> ["Yes", "No", "N/A"]; None when absent or ambiguous."""
    m = ANNOTATION_RE.match(label.strip())
    if not m:
        return None
    opts = m.group("opts").strip()
    # "N/A" contains a slash, so split on "/" only when every part is short and there are 2+ parts.
    for sep in ALLOWED_SEPARATORS:
        if sep in opts:
            parts = _split_options(opts, sep)
            if len(parts) >= 2 and all(0 < len(p) <= 30 for p in parts):
                return parts
    return None


def _split_options(opts: str, sep: str) -> list[str]:
    if sep == "/":
        # Keep "N/A" together.
        protected = re.sub(r"\bN/A\b", "\x00", opts, flags=re.IGNORECASE)
        found = re.findall(r"\bN/A\b", opts, flags=re.IGNORECASE)
        parts = [p.strip() for p in protected.split("/")]
        out = []
        for p in parts:
            while "\x00" in p and found:
                p = p.replace("\x00", found.pop(0), 1)
            out.append(p)
        return [p for p in out if p]
    return [p.strip() for p in opts.split(sep) if p.strip()]


def parse_allowed_cell(value: str) -> list[str] | None:
    """Per-row allowed values from an `allowed_values` column."""
    v = value.strip()
    if not v:
        return None
    if "\n" in v:
        parts = [p.strip() for p in v.replace("\r", "\n").split("\n") if p.strip()]
        return parts or None
    for sep in ALLOWED_SEPARATORS:
        if sep in v:
            parts = _split_options(v, sep)
            if len(parts) >= 2:
                return parts
    return [v]


def is_truthy(value: str) -> bool:
    return value.strip().lower() in TRUTHY


def _column_values(records: list[Record], header_row: int, index: int) -> list[str]:
    out = []
    for r in records:
        if r.ordinal <= header_row or index >= len(r.fields):
            continue
        out.append(r.fields[index].value)
    return out


def _is_narrative(values: list[str]) -> bool:
    """Sentences rather than short picks: long on average and rarely repeated."""
    vals = [v.strip() for v in values if v.strip()]
    if len(vals) < 3:
        return False
    avg = sum(len(v) for v in vals) / len(vals)
    return avg >= 40 and len(set(vals)) / len(vals) >= 0.5


def propose(records: list[Record], delimiter: str, header_row: int | None = None) -> MappingProposal:
    reasons: list[str] = []
    if header_row is None:
        header_row, header_conf = detect_header_row(records)
        if header_conf < CONFIDENCE_THRESHOLD:
            reasons.append("header_row_uncertain")
    header_rec = next((r for r in records if r.ordinal == header_row), None)
    header = header_rec.values if header_rec else ()
    width = max([len(header)] + [len(r.fields) for r in records if r.ordinal > header_row][:500])
    labels = tuple(header) + ("",) * (width - len(header))

    scored = [score_label(lbl) for lbl in labels]
    roles: list[tuple[str, float]] = [
        (role or "vendor_metadata", conf if role else 0.5) for role, conf in scored
    ]

    # Column profiles break ties and fill gaps: the longest-text column is the likeliest question.
    lengths = []
    for i in range(width):
        vals = [v for v in _column_values(records, header_row, i) if v.strip()]
        avg = sum(len(v) for v in vals) / len(vals) if vals else 0.0
        lengths.append(avg)
    q_idx = [i for i, (r, _) in enumerate(roles) if r == "question_text"]
    if len(q_idx) > 1:
        # Several question-like columns: keep the strongest; prefer longer text at equal confidence.
        keep = max(q_idx, key=lambda i: (roles[i][1], lengths[i]))
        for i in q_idx:
            if i != keep and roles[i][1] < 1.0:
                roles[i] = ("vendor_metadata", 0.5)
        if sum(1 for r, _ in roles if r == "question_text") > 1:
            reasons.append("competing_question_text")
    if not any(r == "question_text" for r, _ in roles) and lengths:
        cand = max(range(width), key=lambda i: lengths[i])
        if roles[cand][0] == "vendor_metadata" and lengths[cand] >= 20:
            # Longest text alone is a weak signal; text that reads as questions is a strong one.
            vals = [v for v in _column_values(records, header_row, cand) if v.strip()]
            asks = sum(1 for v in vals if v.rstrip().endswith("?"))
            conf = VALUE_CONFIDENCE if vals and asks / len(vals) >= 0.5 else 0.45
            roles[cand] = ("question_text", conf)
    if not any(r == "response" for r, _ in roles):
        # A header we do not know, holding only Yes/No/N/A-style values, is the response column.
        for i, (role, _) in enumerate(roles):
            if role != "vendor_metadata":
                continue
            vals = [
                v.strip().lower().rstrip(".") for v in _column_values(records, header_row, i) if v.strip()
            ]
            if len(vals) >= 3 and sum(1 for v in vals if v in CHOICE_WORDS) / len(vals) >= 0.8:
                roles[i] = ("response", VALUE_CONFIDENCE)
                break
    resp_i = next((i for i, (r, _) in enumerate(roles) if r == "response"), None)
    if (
        resp_i is not None
        and not any(r in ("explanation", "allowed_values") for r, _ in roles)
        and parse_annotation(labels[resp_i]) is None
        and _is_narrative(_column_values(records, header_row, resp_i))
    ):
        # The only answer column holds sentences, not picks from a list: it is the explanation. Extraction
        # treats a lone unconstrained response as free text anyway; this makes the proposal say so.
        roles[resp_i] = ("explanation", roles[resp_i][1])
    for role in ("response", "explanation", "question_id", "section"):
        idx = [i for i, (r, _) in enumerate(roles) if r == role]
        if len(idx) > 1:
            top = max(roles[i][1] for i in idx)
            winners = [i for i in idx if roles[i][1] == top]
            if len(winners) > 1:
                reasons.append(f"competing_{role}")
            for i in idx:
                if i != winners[0]:
                    roles[i] = ("vendor_metadata", 0.5)

    if not any(r == "question_text" and c >= CONFIDENCE_THRESHOLD for r, c in roles):
        reasons.append("question_text_uncertain")
    if not any(r in ("response", "explanation") and c >= CONFIDENCE_THRESHOLD for r, c in roles):
        reasons.append("response_uncertain")

    constraints: dict[str, dict[str, Any]] = {}
    columns = []
    for i, (role, conf) in enumerate(roles):
        hints: tuple[str, ...] = ()
        if role == "response":
            seen = Counter(v.strip() for v in _column_values(records, header_row, i) if v.strip())
            if 0 < len(seen) <= 8:
                hints = tuple(v for v, _ in seen.most_common(8))
            ann = parse_annotation(labels[i])
            if ann:
                # Proposed only: takes effect when the operator approves the mapping.
                constraints[str(i)] = {"allowed_values": ann, "source": "header_annotation"}
        columns.append(ColumnProposal(i, labels[i], role, round(conf, 3), hints))
    write_authorized = tuple(c.index for c in columns if c.role in ("response", "explanation"))
    return MappingProposal(
        header_row=header_row,
        header=tuple(header),
        fingerprint=fingerprint(delimiter, header_row, tuple(header)),
        columns=tuple(columns),
        write_authorized=write_authorized,
        constraints=constraints,
        confident=not reasons,
        reasons=tuple(reasons),
    )
