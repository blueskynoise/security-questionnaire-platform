"""Encoding and dialect detection (11 §3.1, D15). Nothing is ever converted lossily."""

from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import dataclass

from sqp.core.format_port import FormatError, Problem
from sqp.formats.csv.tokenizer import Record, tokenize

DELIMITERS = (",", ";", "\t", "|")
ENCODINGS = ("utf-8", "utf-16-le", "utf-16-be", "cp1252")
BOMS = {"utf-8": b"\xef\xbb\xbf", "utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}
ENCODING_LABELS = {
    "utf-8": "UTF-8",
    "utf-16-le": "UTF-16 LE",
    "utf-16-be": "UTF-16 BE",
    "cp1252": "Windows-1252",
}
SAMPLE_RECORDS = 200
TERMINATOR_NAMES = {"\r\n": "CRLF", "\n": "LF", "\r": "CR"}


@dataclass(frozen=True)
class Decoded:
    encoding: str
    bom: bytes
    text: str
    needs_confirmation: bool  # Windows-1252 is always confirmed by the operator


def _unsupported(code: str, message: str, offset: int | None = None) -> FormatError:
    return FormatError(Problem(code, message, byte_offset=offset), status="unsupported")


def _malformed(code: str, message: str, offset: int | None = None) -> FormatError:
    return FormatError(Problem(code, message, byte_offset=offset), status="malformed")


def _looks_like_bomless_utf16(data: bytes) -> bool:
    sample = data[:4096]
    if len(sample) < 4 or b"\x00" not in sample:
        return False
    even = sample[0::2].count(0)
    odd = sample[1::2].count(0)
    half = len(sample) / 2
    return max(even, odd) >= 0.3 * half


def decode(data: bytes, encoding: str | None = None) -> Decoded:
    """Decode strictly. With `encoding` given (operator-confirmed), only that encoding is tried."""
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        raise _unsupported("unsupported_encoding", "UTF-32 is not supported", 0)
    detected_bom = next((enc for enc, bom in BOMS.items() if data.startswith(bom)), None)
    if encoding is None:
        if detected_bom:
            encoding = detected_bom
        elif _looks_like_bomless_utf16(data):
            raise _unsupported(
                "bomless_utf16",
                "Looks like UTF-16 without a byte order mark; re-save the file as UTF-8 or UTF-16 with BOM",
            )
        else:
            try:
                data.decode("utf-8")
                encoding = "utf-8"
            except UnicodeDecodeError:
                encoding = "cp1252"
    if encoding not in ENCODINGS:
        raise _unsupported("unsupported_encoding", f"Unsupported encoding {encoding!r}")
    if detected_bom and detected_bom != encoding:
        raise _unsupported(
            "encoding_conflict", f"The byte order mark says {ENCODING_LABELS[detected_bom]}", 0
        )
    if encoding.startswith("utf-16") and detected_bom != encoding:
        raise _unsupported("bomless_utf16", "UTF-16 is supported only with a byte order mark")
    bom = BOMS.get(encoding, b"") if detected_bom == encoding else b""
    body = data[len(bom) :]
    if encoding.startswith("utf-16") and len(body) % 2:
        raise _malformed("invalid_encoding", "UTF-16 data has an odd number of bytes", len(data) - 1)
    try:
        text = body.decode(encoding)  # strict
    except UnicodeDecodeError as exc:
        code = "unsupported_encoding" if encoding == "cp1252" else "invalid_encoding"
        msg = (
            "The file is neither valid UTF-8 nor Windows-1252"
            if encoding == "cp1252"
            else f"Invalid {ENCODING_LABELS[encoding]} byte sequence"
        )
        err = FormatError(
            Problem(code, msg, byte_offset=len(bom) + exc.start),
            status="unsupported" if encoding == "cp1252" else "malformed",
        )
        raise err from None
    return Decoded(encoding, bom, text, needs_confirmation=encoding == "cp1252")


def _sample(text: str, delimiter: str, encoding: str, base: int) -> list[Record]:
    return list(
        itertools.islice(tokenize(text, delimiter=delimiter, encoding=encoding, base=base), SAMPLE_RECORDS)
    )


@dataclass(frozen=True)
class DelimiterChoice:
    delimiter: str
    confidence: float
    ambiguous: bool
    candidates: dict[str, dict[str, float]]


def detect_delimiter(decoded: Decoded) -> DelimiterChoice:
    """Pick the delimiter whose field counts are most consistent across the first records."""
    stats: dict[str, dict[str, float]] = {}
    errors: list[tuple[int, FormatError]] = []
    for delim in DELIMITERS:
        try:
            records = _sample(decoded.text, delim, decoded.encoding, len(decoded.bom))
        except FormatError as exc:
            errors.append((exc.problem.byte_offset or 0, exc))
            continue
        counts = [len(r.fields) for r in records if not r.is_blank()]
        if not counts:
            continue
        modal, freq = Counter(counts).most_common(1)[0]
        stats[delim] = {"modal_fields": modal, "consistency": freq / len(counts)}
    viable = {d: s for d, s in stats.items() if s["modal_fields"] >= 2}
    if not viable:
        if not stats and errors:  # every candidate failed: report the failure found furthest in
            raise max(errors, key=lambda e: e[0])[1]
        return DelimiterChoice(",", 0.0, True, stats)
    ranked = sorted(
        viable.items(), key=lambda kv: (kv[1]["consistency"], kv[1]["modal_fields"]), reverse=True
    )
    best, best_s = ranked[0]
    ambiguous = len(ranked) > 1 and ranked[1][1]["consistency"] >= best_s["consistency"] - 0.05
    confidence = best_s["consistency"] * (0.5 if ambiguous else 1.0)
    return DelimiterChoice(best, round(confidence, 3), ambiguous, stats)


def terminator_summary(records: list[Record]) -> dict[str, int]:
    c = Counter(TERMINATOR_NAMES[r.terminator] for r in records if r.terminator)
    return {k: c.get(k, 0) for k in ("CRLF", "LF", "CR")}


def multiline_convention(records: list[Record]) -> str | None:
    """The line break used inside quoted multiline fields, if the file has any."""
    c: Counter[str] = Counter()
    for r in records:
        for f in r.fields:
            if f.quoted and ("\n" in f.value or "\r" in f.value):
                crlf = f.value.count("\r\n")
                c["\r\n"] += crlf
                c["\n"] += f.value.count("\n") - crlf
                c["\r"] += f.value.count("\r") - crlf
    if not c:
        return None
    return TERMINATOR_NAMES[c.most_common(1)[0][0]]


def dominant_terminator(summary: dict[str, int]) -> str:
    if not any(summary.values()):
        return "CRLF"  # RFC 4180 default for a single-record file with no terminator
    return max(("CRLF", "LF", "CR"), key=lambda k: summary[k])


def non_ascii_preview(text: str, limit: int = 20) -> list[dict[str, object]]:
    """Distinct non-ASCII characters with a short context, for confirming Windows-1252."""
    seen: dict[str, dict[str, object]] = {}
    for i, ch in enumerate(text):
        if ord(ch) > 127 and ch not in seen:
            ctx = text[max(0, i - 20) : i + 20].replace("\r", " ").replace("\n", " ")
            seen[ch] = {"char": ch, "codepoint": f"U+{ord(ch):04X}", "context": ctx}
            if len(seen) >= limit:
                break
    return list(seen.values())
