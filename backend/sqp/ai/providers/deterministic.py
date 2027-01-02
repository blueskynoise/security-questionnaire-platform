"""A rule-based stand-in for a model: no network, no cost, fully reproducible (tests, offline demos).

It is NOT AI and makes no semantic judgment. It answers with the offered statement that shares the most
words with the question, and reports "insufficient" when none shares enough. Every draft it produces is
labelled as coming from this provider. It is enabled only with SQP_AI_DETERMINISTIC_PROVIDER=true.
"""

from __future__ import annotations

import json
import re

from sqp.ai.providers.base import OutboundRequest, ProviderResult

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


class DeterministicProvider:
    def check(self, model: str, credential_ref: str | None) -> None:
        return None

    def complete(self, request: OutboundRequest) -> ProviderResult:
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
