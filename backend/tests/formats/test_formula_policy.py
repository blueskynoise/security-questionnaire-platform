"""Formula-like value classification and V7 handling (11 §5.5, D12, INV-9 at the adapter level)."""

from __future__ import annotations

import pytest

from sqp.formats.csv.formula import classify

from .corpus import read
from .helpers import export, load


@pytest.mark.parametrize(
    "value",
    [
        "=1+1",
        "@SUM(A1)",
        '=HYPERLINK("http://x")',
        "-SUM(A1:A9)",
        "+A1",
        "-A1+B1",
        "+1-2",
        "\t=cmd",
        "\r@x",
        "- cmd|' /C calc'!A0",
        "-'Sheet 1'!A1",
        "+Sheet1!B2",
        # Review H1: classic DDE payloads behind arithmetic, and expressions after a second sign.
        "+2+5+cmd|' /C calc'!A0",
        "-2+3+cmd|' /C calc'!A0",
        "+ 2+cmd|' /C calc'!A0",
        "-+A1",
        "--A1",
        "-(1)",
        '-"a"&"b"',
        "+1.5E3*2",
        "-1%+1",
        "+1+SUM(A1)",
        "-5*A2",
    ],
)
def test_executable_risk(value: str) -> None:
    assert classify(value) == "executable_risk"


@pytest.mark.parametrize(
    "value",
    [
        "- Encryption at rest\n- Encryption in transit",
        "+ Additional controls apply",
        "• Bullet point",
        "- Encryption (AES-256) at rest",
        "- ISO27001 certified",
    ],
)
def test_leading_symbol_text(value: str) -> None:
    assert classify(value) == "leading_symbol_text"


@pytest.mark.parametrize(
    "value",
    [
        "Yes",
        "-1",
        "+44 20 7946 0000",
        "+44 (0)20 7946 0000",
        "",
        "Email us at sec@example.test",
        "a=b",
        "-15%",
    ],
)
def test_safe(value: str) -> None:
    assert classify(value) == "safe"


def test_executable_value_blocks_until_acknowledged() -> None:
    L = load(read("corpus", "utf8.csv"))
    e = export(L, {0: {"choice": "Yes", "text": '=HYPERLINK("x")'}})
    assert e.blocking() == ["V7"]
    assert e.plan.applied == 1  # the choice is still planned; the formula field is held back
    e = export(L, {0: {"choice": "Yes", "text": '=HYPERLINK("x")'}}, acknowledged_formulas=[("q0", "text")])
    assert e.blocking() == []
    v7 = [i for i in e.plan.issues if i.check == "V7"]
    assert v7[0].severity == "info" and v7[0].detail["acknowledged"]
    assert b'=HYPERLINK(""x"")' in e.data  # written exactly as approved; never silently altered


def test_bullet_list_is_informational_only() -> None:
    L = load(read("corpus", "utf8.csv"))
    e = export(L, {0: {"choice": "Yes", "text": "- Encrypted at rest\n- Encrypted in transit"}})
    assert e.blocking() == []
    assert [i.severity for i in e.plan.issues if i.check == "V7"] == ["info"]


def test_customer_formula_fields_reported_and_untouched() -> None:
    original = read("corpus", "formula-metadata.csv")
    L = load(original)
    e = export(L, {0: {"choice": "Yes", "text": "plain"}})
    notice = [i for i in e.plan.issues if i.check == "customer_formula"]
    assert notice and notice[0].severity == "info" and notice[0].detail["count"] == 3
    assert e.data.splitlines()[1].startswith(b'=HYPERLINK("x"),')
