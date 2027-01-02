"""A rule-based stand-in for a model: no network, no cost, fully reproducible (tests, offline demos).

It is NOT AI and makes no semantic judgment. It answers with the offered statement that shares the most
words with the question, and reports "insufficient" when none shares enough. Every draft it produces is
labelled as coming from this provider. It is enabled only with SQP_AI_DETERMINISTIC_PROVIDER=true.
"""

from __future__ import annotations

import json
import re
from typing import Any

from sqp.ai.providers.base import OutboundRequest, ProviderResult
from sqp.normalization import topics
from sqp.normalization.features import extract
from sqp.processing.eligibility import Workload

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "our",
        "the",
        "to",
        "we",
        "what",
        "when",
        "which",
        "who",
        "with",
        "you",
        "your",
        "yes",
        "no",
        "any",
        "all",
    }
)


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


def _arranged(request: OutboundRequest) -> dict[str, Any]:
    """Arrange past answers by shared words, for tests and demonstrations of building the library.
    Sentences whose wording shows no difference at all become one statement."""
    question = ""
    ws: list[topics.Wording] = []
    numbers: list[int] = []
    for n, item in enumerate(request.items, 1):
        if item.kind == "question":
            question = item.text
            continue
        ws.append(topics.Wording(str(n), item.text, question, extract(item.text)))
        numbers.append(n)
    out = []
    for t in topics.by_rules(ws):
        merged: list[list[int]] = []
        for i in sorted(i for s in t.statements for i in s.members):
            same = next((m for m in merged if ws[m[0]].features.key() == ws[i].features.key()), None)
            if same is None:
                merged.append([i])
            else:
                same.append(i)
        relation = (
            "single"
            if len(merged) == 1
            else t.relation
            if t.relation in topics.MODEL_RELATIONS
            else "strength"
        )
        out.append(
            {
                "question": t.question,
                "area": "other",
                "statements": [
                    {
                        "text": ws[m[0]].text,
                        "from": [numbers[i] for i in m],
                        "scope": "",
                        "time": "current",
                        "share": "unsure",
                        "check": "",
                    }
                    for m in merged
                ],
                "relation": relation,
                "decide": "Which of these is right?" if len(merged) > 1 else "",
            }
        )
    return {"topics": out, "set_aside": []}


class DeterministicProvider:
    def check(self, model: str, credential_ref: str | None) -> None:
        return None

    def complete(self, request: OutboundRequest) -> ProviderResult:
        if request.permit.workload is Workload.NORMALIZATION:
            arranged = _arranged(request)
            return ProviderResult(
                output=arranged,
                input_tokens=sum(len(i.text) for i in request.items) // 4,
                output_tokens=len(json.dumps(arranged)) // 4,
                stop_reason="end_turn",
            )
        question = next((i.text for i in request.items if i.kind == "question"), "")
        qw = _words(question)
        best: tuple[float, str, str] | None = None
        for i in request.items:
            if i.kind != "knowledge_revision":
                continue
            sw = _words(i.text)
            score = len(qw & sw) / len(qw | sw) if qw | sw else 0.0
            if best is None or score > best[0]:
                best = (score, i.id, i.text)
        if best is None or best[0] < 0.08:
            out = {
                "status": "insufficient",
                "stance": "none",
                "answer": "",
                "citations": [],
                "missing": [],
                "explanation": "[Deterministic test provider] No offered statement shares enough words.",
            }
        else:
            out = {
                "status": "answered",
                "stance": "yes" if not re.search(r"\b(not|never|no)\b", best[2].lower()) else "no",
                "answer": best[2],
                "citations": [best[1]],
                "missing": [],
                "explanation": "[Deterministic test provider] Uses the statement with the most shared words.",
            }
        text = json.dumps(out)
        return ProviderResult(
            output=out if request.schema else text,
            input_tokens=sum(len(i.text) for i in request.items) // 4,
            output_tokens=len(text) // 4,
            stop_reason="end_turn",
        )
