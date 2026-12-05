"""Span-preserving CSV tokenizer (11 §3.2).

Python's `csv` module does not expose byte positions, so this tokenizer scans the decoded text and maps
every boundary back to a byte offset in the original file. Mapping is incremental (each segment between
two boundaries is encoded once), so the cost is linear in the input. For ASCII text in an
ASCII-compatible encoding the map is the identity plus the BOM length.

Grammar (RFC 4180 with the deviations real templates need):
- fields are separated by one delimiter character;
- records end with CRLF, LF or CR, recorded per record; the last record may have no terminator;
- a field that starts with the quote character is quoted: it runs to the next unpaired quote, doubled
  quotes stand for one quote, and it must be followed by a delimiter, a terminator or the end of input;
- an unquoted field runs to the next delimiter or line break and may contain quote characters literally.

Anything else fails the whole document with its location: an unterminated quote, text after a closing
quote (with a specific reason when it looks like backslash escaping), or a NUL character.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from sqp.core.format_port import FormatError, Problem

ASCII_COMPATIBLE = frozenset({"utf-8", "cp1252"})


@dataclass(frozen=True, slots=True)
class Field:
    index: int
    start: int  # byte offset in the original file, including any quotes
    end: int  # exclusive
    quoted: bool
    value: str


@dataclass(frozen=True, slots=True)
class Record:
    ordinal: int
    start: int
    end: int  # exclusive; the terminator follows
    terminator: str  # "", "\n", "\r\n" or "\r"
    term_end: int  # byte offset after the terminator
    fields: tuple[Field, ...]
    line: int  # 1-based physical line where the record starts

    @property
    def values(self) -> tuple[str, ...]:
        return tuple(f.value for f in self.fields)

    def is_blank(self) -> bool:
        return all(not f.value.strip() for f in self.fields)


class _OffsetMap:
    """Monotonic text-index -> byte-offset map."""

    def __init__(self, text: str, encoding: str, base: int) -> None:
        self.text = text
        self.encoding = encoding
        self.base = base
        self.identity = encoding in ASCII_COMPATIBLE and text.isascii()
        self.width = 2 if encoding.startswith("utf-16") and text.isascii() else 0
        self._ci = 0
        self._bi = base

    def __call__(self, i: int) -> int:
        if self.identity:
            return self.base + i
        if self.width:
            return self.base + 2 * i
        if i < self._ci:  # not expected: callers ask in increasing order
            self._ci, self._bi = 0, self.base
        self._bi += len(self.text[self._ci : i].encode(self.encoding))
        self._ci = i
        return self._bi


def _line_of(text: str, i: int) -> int:
    # Count CRLF, CR and LF line breaks before i.
    head = text[:i]
    return head.count("\n") + head.count("\r") - head.count("\r\n") + 1


def tokenize(
    text: str,
    *,
    delimiter: str,
    encoding: str,
    base: int = 0,
    quote: str = '"',
    max_records: int | None = None,
    max_field_chars: int | None = None,
) -> Iterator[Record]:
    """Yield records with byte spans. Raises FormatError (with location) on malformed input."""
    if len(delimiter) != 1 or delimiter in "\r\n" or delimiter == quote:
        raise ValueError("invalid delimiter")
    nul = text.find("\x00")
    if nul >= 0:
        raise FormatError(
            Problem(
                "nul_byte",
                "NUL character in input",
                byte_offset=base + len(text[:nul].encode(encoding)),
                line=_line_of(text, nul),
            )
        )
    offset = _OffsetMap(text, encoding, base)
    d = re.escape(delimiter)
    q = re.escape(quote)
    quoted_re = re.compile(f"{q}[^{q}]*(?:{q}{q}[^{q}]*)*{q}")
    unquoted_re = re.compile(f"[^{d}\\r\\n]*")
    pos = 0
    n = len(text)
    ordinal = 0
    line = 1

    def fail(code: str, message: str, at: int) -> FormatError:
        return FormatError(Problem(code, message, byte_offset=offset(at), line=_line_of(text, at)))

    while pos < n:
        if max_records is not None and ordinal >= max_records:
            raise FormatError(
                Problem("limit_exceeded", f"More than {max_records} records", detail={"limit": max_records}),
                status="unsupported",
            )
        rec_start = pos
        rec_line = line
        fields: list[Field] = []
        while True:
            fstart = pos
            if pos < n and text[pos] == quote:
                m = quoted_re.match(text, pos)
                if m is None:
                    raise fail("unterminated_quote", "Quoted field is never closed", pos)
                pos = m.end()
                raw = text[fstart + 1 : pos - 1]
                value = raw.replace(quote + quote, quote)
                if pos < n and text[pos] not in (delimiter, "\r", "\n"):
                    if text[pos - 2] == "\\":
                        raise fail(
                            "backslash_escape",
                            "Backslash-escaped quotes are not supported; quotes must be doubled",
                            pos - 2,
                        )
                    raise fail("text_after_closing_quote", "Unexpected text after a closing quote", pos)
                line += raw.count("\n") + raw.count("\r") - raw.count("\r\n")
                is_quoted = True
            else:
                m = unquoted_re.match(text, pos)
                assert m is not None
                pos = m.end()
                value = text[fstart:pos]
                is_quoted = False
            if max_field_chars is not None and len(value) > max_field_chars:
                raise FormatError(
                    Problem(
                        "limit_exceeded",
                        f"A field is longer than {max_field_chars} characters",
                        byte_offset=offset(fstart),
                        line=_line_of(text, fstart),
                        detail={"limit": max_field_chars},
                    ),
                    status="unsupported",
                )
            fields.append(Field(len(fields), offset(fstart), offset(pos), is_quoted, value))
            if pos < n and text[pos] == delimiter:
                pos += 1
                continue
            break
        rec_end = pos
        if pos < n:
            term = "\r\n" if text.startswith("\r\n", pos) else text[pos]
            pos += len(term)
            line += 1
        else:
            term = ""
        yield Record(ordinal, offset(rec_start), offset(rec_end), term, offset(pos), tuple(fields), rec_line)
        ordinal += 1
