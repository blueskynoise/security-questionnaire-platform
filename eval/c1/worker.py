"""The application's background worker with one substitution, for out-of-band model evaluation.

When an API key cannot be used from the evaluation machine, answers are obtained out of band (see
oob.py) and replayed. This worker is `python -m sqp worker` with the "deterministic" provider name bound
to a file-backed provider instead of the rule-based stand-in. Everything else is the product: retrieval,
eligibility, the processing boundary, the usage ledger, validation, citation re-checks and saving.

  C1_OOB_DIR/requests/<key>.json   written for every request the product would send to a model
                                   (the registered prompt, the schema and the exact user message)
  C1_OOB_DIR/answers/<key>.json    read if present: the model's JSON output for that request

<key> is the SHA-256 of the prompt id, its digest and the user message, so a request that changes in
any way (a different question, statement set or prompt) never reuses an old answer. A request with no
answer yet gets "insufficient", which stores nothing, so the question can be drafted by a later run. For
building the library it gets an unusable reply, which is not stored either.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.budget import UsageLedger
from sqp.ai.gateway import AIGateway
from sqp.ai.providers.anthropic import items_message
from sqp.ai.providers.base import OutboundRequest, ProviderError, ProviderResult
from sqp.config import Settings
from sqp.ai.access import set_gateway_factory
from sqp.generation.prompts import PROMPTS
from sqp.library.prompts import ARRANGE

PENDING = {
    "status": "insufficient", "stance": "none", "answer": "", "citations": [], "missing": [],
    "explanation": "[C1 out-of-band capture] No model answer has been recorded for this request yet.",
}  # fmt: skip


def request_key(prompt_id: str, digest: str, message: str) -> str:
    return hashlib.sha256(json.dumps([prompt_id, digest, message]).encode()).hexdigest()[:32]


class FileProvider:
    def __init__(self, root: Path) -> None:
        self.requests, self.answers = root / "requests", root / "answers"
        self.requests.mkdir(parents=True, exist_ok=True)
        self.answers.mkdir(parents=True, exist_ok=True)

    def complete(self, request: OutboundRequest) -> ProviderResult:
        prompt = request.permit.prompt
        message = items_message(request)
        key = request_key(prompt.id, prompt.digest, message)
        record = {"key": key, "prompt_id": prompt.id, "system": request.system, "schema": request.schema, "message": message}
        (self.requests / f"{key}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
        answer = self.answers / f"{key}.json"
        if not answer.exists() and prompt.id == ARRANGE.id:
            # Not a usable arrangement, so the product stores nothing and asks again in the next build.
            return ProviderResult(output={}, input_tokens=0, output_tokens=0, stop_reason="end_turn")
        if not answer.exists():
            return ProviderResult(output=PENDING, input_tokens=0, output_tokens=0, stop_reason="end_turn")
        try:
            out = json.loads(answer.read_text())
        except ValueError:
            raise ProviderError("invalid_output", retryable=False, billed=True) from None
        # Rough token counts from characters: out-of-band answers carry no provider usage report.
        tin = (len(request.system) + len(request.schema or "") + len(message)) // 4
        return ProviderResult(output=out, input_tokens=tin, output_tokens=len(answer.read_text()) // 4, stop_reason="end_turn")


def main() -> int:
    from sqp.jobs.app import app
    from sqp.wiring import register_adapters

    root = Path(os.environ["C1_OOB_DIR"])
    register_adapters()

    def gateway(sessions: sessionmaker[Session], settings: Settings) -> AIGateway:
        return AIGateway(sessions, settings, {"deterministic": FileProvider(root)}, [*PROMPTS, ARRANGE], usage=UsageLedger(sessions, settings))

    set_gateway_factory(gateway)

    async def run() -> None:
        async with app.open_async():
            await app.run_worker_async(install_signal_handlers=True)

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
