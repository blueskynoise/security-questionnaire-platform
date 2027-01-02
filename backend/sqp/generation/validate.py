"""Deterministic checks of a generated answer against the statements it cites (no model involved).

These are observations, not judgments of truth: each flag names something a reviewer should look at.
They catch the common ways a draft can say more than its support - a number, an absolute, a commitment
or a customer name that no cited statement contains - and citations to anything that was not offered.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

STATUSES = ("answered", "partial", "insufficient", "false_premise", "needs_clarification", "conflicting")
UNANSWERED = ("insufficient", "needs_clarification", "conflicting")
STANCES = ("yes", "no", "partial", "not_applicable", "none")
MAX_ANSWER = 4000
LONG_ANSWER = 1500
MAX_EXPLANATION = 400

_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?:\s?%)?")
_ABSOLUTES = (
    "all",
    "every",
    "always",
    "never",
    "guarantee",
    "guaranteed",
    "guarantees",
    "ensure",
    "ensures",
    "fully",
    "completely",
    "entire",
    "entirely",
    "mandatory",
    "required",
    "must",
    "100%",
)
_COMMITMENTS = re.compile(
    r"\b(we will|will (?:notify|provide|delete|inform|remediate)|commit(?:s|ted)? to|shall|agree to)\b", re.I
)
_PSEUDONYM = re.compile(r"\bCustomer-[0-9a-f]{8}\b")
_WORD = re.compile(r"[a-z0-9%]+")


@dataclass
class Checked:
    status: str
    stance: str
    answer: str
    citations: list[str]
    missing: list[str]
    explanation: str
    flags: list[str] = field(default_factory=list)


def _norm_number(n: str) -> str:
    return n.replace(" ", "").replace(",", "")


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def parse(output: Any) -> Checked | None:
    """Shape check of the structured output. None when it does not match the schema at all."""
    if not isinstance(output, Mapping):
        return None
    status, stance = output.get("status"), output.get("stance")
    answer, explanation = output.get("answer"), output.get("explanation")
    cites, missing = output.get("citations"), output.get("missing")
    if status not in STATUSES or stance not in STANCES:
        return None
    if not isinstance(answer, str) or not isinstance(explanation, str):
        return None
    if not isinstance(cites, list) or not all(isinstance(c, str) for c in cites):
        return None
    if not isinstance(missing, list) or not all(isinstance(m, str) for m in missing):
        return None
    return Checked(
        status=status,
        stance=stance,
        answer=answer.strip()[:MAX_ANSWER],
        citations=list(dict.fromkeys(cites)),
        missing=[m.strip()[:300] for m in missing if m.strip()][:10],
        explanation=explanation.strip()[:MAX_EXPLANATION],
    )


def check(
    result: Checked,
    offered: Mapping[str, str],
    *,
    customer_pseudonyms: Mapping[str, str] | None = None,
) -> Checked:
    """`offered` maps each offered statement id to its text. Returns the result with flags, unknown
    citations removed and known customer pseudonyms restored. An answer that is empty or cites nothing it
    was offered gets the status "invalid": the draft broke a rule, which says nothing about whether the
    approved knowledge could have answered the question."""
    flags: list[str] = []
    cites = [c for c in result.citations if c in offered]
    if len(cites) != len(result.citations):
        flags.append("unknown_citation")
    answer, explanation, missing = result.answer, result.explanation, list(result.missing)
    # The reviewer reads the explanation and the unsupported parts too, so every field is restored.
    for token, name in (customer_pseudonyms or {}).items():
        answer = answer.replace(token, name)
        explanation = explanation.replace(token, name)
        missing = [m.replace(token, name) for m in missing]
    if _PSEUDONYM.search(answer):
        flags.append("unrecognized_customer_reference")
    status = result.status
    # "false_premise" without an answer is legitimate: the statements may not allow a correction.
    if status in ("answered", "partial") and not answer:
        status = "invalid"
        flags.append("empty_answer")
    if status in ("answered", "partial", "false_premise") and not cites and (answer or status == "answered"):
        status = "invalid"
        flags.append("uncited")
    if status in (*UNANSWERED, "invalid"):
        answer = ""
    support = " ".join(offered[c] for c in cites)
    support_numbers = {_norm_number(n) for n in _NUMBER.findall(support)}
    if answer:
        if any(_norm_number(n) not in support_numbers for n in _NUMBER.findall(answer)):
            flags.append("unsupported_number")
        sw, aw = _words(support), _words(answer)
        if any(a in aw and a not in sw for a in _ABSOLUTES):
            flags.append("stronger_assertion")
        if _COMMITMENTS.search(answer) and not _COMMITMENTS.search(support):
            flags.append("new_commitment")
        if len(answer) > LONG_ANSWER:
            flags.append("long_answer")
    if status == "partial":
        flags.append("partial_support")
    if status == "false_premise" and answer:
        flags.append("false_premise")
    return Checked(
        status=status,
        stance=result.stance,
        answer=answer,
        citations=cites,
        missing=missing,
        explanation=explanation,
        flags=list(dict.fromkeys(result.flags + flags)),
    )


_STANCE_WORDS: dict[str, tuple[str, ...]] = {
    "yes": ("yes", "y", "true", "compliant", "implemented"),
    "no": ("no", "n", "false", "non-compliant", "not implemented"),
    "partial": ("partial", "partially", "partly", "in progress"),
    "not_applicable": ("n/a", "na", "not applicable", "not-applicable"),
}


def choice_for(
    stance: str, allowed: Sequence[str] | None, has_choice_column: bool
) -> tuple[str | None, bool]:
    """Map the model's yes/no stance onto the template's own choice spelling. Returns (choice,
    needs_review). With no allowed list, a plain Yes/No is used; an unmappable stance leaves the choice
    empty for the reviewer."""
    if stance == "none" or not has_choice_column:
        return None, False
    words = _STANCE_WORDS.get(stance, ())
    if allowed:
        for a in allowed:
            if a.strip().lower() in words:
                return a, False
        return None, True
    return {"yes": "Yes", "no": "No", "not_applicable": "N/A"}.get(stance), stance == "partial"
