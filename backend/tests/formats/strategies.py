"""Hypothesis strategies for well-formed CSV documents with known field values."""

from __future__ import annotations

from hypothesis import strategies as st

TEXT_ALPHABET = st.characters(
    codec="utf-8",
    exclude_categories=("Cs",),
    exclude_characters="\x00",
)
CP1252_ALPHABET = st.sampled_from(list("abcXYZ 019,;|\t\"'\r\n=+-@éèüß€“”–—…™"))


def field_value(alphabet: st.SearchStrategy[str] = TEXT_ALPHABET) -> st.SearchStrategy[str]:
    return st.text(alphabet, max_size=12)


@st.composite
def csv_document(
    draw: st.DrawFn,
    *,
    delimiter: str = ",",
    alphabet: st.SearchStrategy[str] = TEXT_ALPHABET,
    min_rows: int = 1,
    max_rows: int = 8,
) -> tuple[str, list[list[str]]]:
    """Return (text, rows) where rows are the decoded field values."""
    ncols = draw(st.integers(1, 5))
    nrows = draw(st.integers(min_rows, max_rows))
    rows: list[list[str]] = []
    parts: list[str] = []
    for r in range(nrows):
        width = draw(st.sampled_from([ncols, ncols, ncols, max(1, ncols - 1), ncols + 1]))
        values = [draw(field_value(alphabet)) for _ in range(width)]
        tokens = []
        for v in values:
            must = any(c in v for c in (delimiter, '"', "\r", "\n")) or v.startswith('"')
            if must or draw(st.booleans()):
                tokens.append('"' + v.replace('"', '""') + '"')
            else:
                tokens.append(v)
        line = delimiter.join(tokens)
        if line == "" and width == 1:
            values = [""]
        rows.append(values)
        last = r == nrows - 1
        term = draw(st.sampled_from(["\r\n", "\n", "\r"]))
        if last and draw(st.booleans()):
            term = ""
        if line == "" and term.startswith("\n") and parts and parts[-1].endswith("\r"):
            # CR then an empty LF-terminated record is byte-identical to one CRLF: not representable.
            term = "\r"
        if line == "" and last and term == "":
            # An empty final record without a terminator does not exist in the byte stream.
            rows.pop()
            break
        parts.append(line + term)
    return "".join(parts), rows
