"""Contextual formula-like value classification (11 §5.5, D12).

Classes:
- `executable_risk`: could run as a formula in spreadsheet software. Must be resolved before export.
- `leading_symbol_text`: starts with a symbol followed by prose (e.g. a "- " bullet list). Informational.
- `safe`: anything else.
"""

from __future__ import annotations

import re
from typing import Literal

FormulaClass = Literal["executable_risk", "leading_symbol_text", "safe"]

# A function name directly followed by "(" (a space before "(" reads as prose: "- Encryption (AES)").
_FUNC = re.compile(r"\s*[A-Za-z_][A-Za-z0-9_.]*\(")
# A cell reference or range that stands alone or is followed by an operator ("-A1+B1", "+A1:B2").
_CELL = re.compile(r"\s*\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?\s*(?:$|[-+*/^&,)])")
_DDE = re.compile(r"\s*[A-Za-z0-9_.]+\|")
_SHEET = re.compile(r"\s*(?:'[^']+'|[A-Za-z0-9_.]+)!\$?[A-Za-z]{1,3}\$?\d+")
_ARITH = re.compile(r"\s*[\d.]+\s*(?:[-+*/^&]\s*\(?\s*[\d.]+\s*\)?\s*)+$")
_PROSE = re.compile(r"\s+\S")


def classify(value: str) -> FormulaClass:
    if not value:
        return "safe"
    first = value.split("\n", 1)[0]
    if not first:
        return "safe"
    c = first[0]
    if c in "=@":
        return "executable_risk"
    if c in "\t\r":
        rest = first.lstrip("\t\r")
        return "executable_risk" if rest and classify(rest) == "executable_risk" else "safe"
    if c in "+-":
        rest = first[1:]
        if any(p.match(rest) for p in (_FUNC, _CELL, _DDE, _SHEET, _ARITH)):
            return "executable_risk"
        if _PROSE.match(rest):
            return "leading_symbol_text"
        return "safe"
    if c == "•" and _PROSE.match(first[1:]):
        return "leading_symbol_text"
    return "safe"
