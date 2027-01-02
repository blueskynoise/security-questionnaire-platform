"""Asking a model about groups of past answers, through the gateway and only about what it may read.

Results are stored group by group, so an interrupted or repeated analysis sends nothing twice. Any group
without a usable result is arranged by the rules; an analysis never fails because a model did."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.budget import BudgetExceeded
from sqp.ai.gateway import AIGateway, Cancelled, ProviderUnavailable
from sqp.ai.providers.base import ProviderError
from sqp.config import Settings
from sqp.history import restriction
from sqp.ids import uuid7
from sqp.library.prompts import ARRANGE
from sqp.models import LibraryResult
from sqp.normalization import differences, engine, topics
from sqp.normalization.text import nfkc
from sqp.processing.boundary import Derived, Excerpt, Item, ProcessingDenied, Ref, filter_eligible
from sqp.processing.eligibility import Workload

logger = logging.getLogger(__name__)
AT_ONCE = 4
ATTEMPTS = 2
MAX_OUTPUT = 20_000
EFFORT = "medium"
GIVE_UP_AFTER = 3  # failures in a row
# Errors that the next request would meet too.
FATAL = frozenset(
    {"credential_missing", "auth_failed", "permission_denied", "model_not_found", "bad_request"}
)


def verbatim(answer: str, claim: str) -> str | None:
    """The part of a stored answer that a claim was taken from, exactly as written. The analysis reads
    answers with their punctuation normalized; what is sent must be the stored text."""
    if claim in answer:
        return claim
    plain, origin = [], []
    for n, ch in enumerate(answer):
        for c in nfkc(ch):
            plain.append(c)
            origin.append(n)
    at = "".join(plain).find(claim)
    return answer[origin[at] : origin[at + len(claim) - 1] + 1] if at >= 0 else None


class Reader:
    """Answers `topics.arrange`'s questions: from stored results, and from the model when `send` is on."""

    def __init__(
        self,
        sessions: sessionmaker[Session],
        settings: Settings,
        gateway: AIGateway | None,
        run_id: uuid.UUID,
        destination_id: uuid.UUID | None,
        model: str,
        cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[int, int], None] = lambda done, total: None,
        own: Sequence[str] = (),
    ) -> None:
        self._sessions, self._settings, self._gateway = sessions, settings, gateway
        self._run_id, self._dest, self._model = run_id, destination_id, model
        self._cancelled, self._progress = cancelled, progress
        self._own = own  # what the company calls itself: not the name of a product
        self._send = gateway is not None and destination_id is not None
        self._items: dict[str, tuple[Item, uuid.UUID, str]] = {}  # wording -> what to send for it
        self._known: dict[str, tuple[list[str | None], Any]] = {}
        self._lock = threading.Lock()
        self.stats: Counter[str] = Counter()
        self.stopped: str | None = None
        self._failures = 0
        self._done = self._total = 0
        self.used: set[str] = set()
        self._names: frozenset[str] = frozenset()

    # --- What may be sent ---------------------------------------------------------------------------

    def prepare(
        self, db: Session, result: engine.Result, ws: Sequence[topics.Wording], clusters: Sequence[int]
    ) -> None:
        """Find, for every wording, the first past answer with it that AI may read."""
        from sqp.models import AnswerVersion, Question

        if not self._send:
            return
        assert self._dest is not None
        closed = restriction.unreadable_wordings(db)  # restricted or on hold, whoever else said the same
        waiting = {
            w.key: list(result.clusters[c].claims)
            for w, c in zip(ws, clusters, strict=True)
            if not closed & set(result.clusters[c].digests)
        }
        choices = {w.key: w.choice for w in ws}
        for _ in range(5):
            tries: list[tuple[str, Item, uuid.UUID, str]] = []
            ids = {k: uuid.UUID(result.claims[c[0]].record) for k, c in waiting.items() if c}
            rows = {
                r.id: r
                for r in db.execute(
                    select(
                        AnswerVersion.id,
                        AnswerVersion.text,
                        Question.id.label("qid"),
                        Question.text.label("q"),
                    )
                    .join(Question, Question.id == AnswerVersion.question_id)
                    .where(AnswerVersion.id.in_(list(ids.values())))
                )
            }
            for k, avid in ids.items():
                claim = result.claims[waiting[k].pop(0)]
                row = rows[avid]
                ref = Ref("answer_version", avid)
                item: Item | None = None
                if choices[k]:
                    item = Derived(f"Answered only: {choices[k]}.", (ref,))
                elif (found := verbatim(row.text or "", claim.text)) is not None:
                    item = Excerpt(ref, found)
                if item is not None:
                    tries.append((k, item, row.qid, row.q))
            if not tries:
                break
            pairs = [x for _, item, qid, _ in tries for x in (item, Ref("question", qid))]
            found_ok = filter_eligible(
                db, self._settings, workload=Workload.NORMALIZATION, destination_id=self._dest, items=pairs
            )
            for n, (k, item, qid, q) in enumerate(tries):
                if not found_ok[2 * n][1].reasons and not found_ok[2 * n + 1][1].reasons:
                    self._items[k] = (item, qid, q)
                    waiting.pop(k)
        self.stats["wordings_not_readable"] = len(ws) - len(self._items)

    # --- Asking -------------------------------------------------------------------------------------

    def ask(self, ws: Sequence[topics.Wording]) -> topics.Ask:
        # Names are found in everything at once: one that is a plain word elsewhere is no name.
        self._names = differences.names((t for w in ws for t in (w.text, w.question)), own=self._own)

        def groups(ids: list[list[int]]) -> list[topics.Judgement | None]:
            keys = [_group_key([ws[i] for i in g]) for g in ids]
            self._recall(keys)
            todo = [(k, g) for k, g in zip(keys, ids, strict=True) if k not in self._known]
            self.stats["groups"] += len(ids)
            self.stats["groups_reused"] += len(ids) - len(todo)
            if self._send and todo:
                with self._lock:
                    self._total += len(todo)
                self._progress(self._done, self._total)
                with ThreadPoolExecutor(max_workers=AT_ONCE, thread_name_prefix="library") as pool:
                    list(pool.map(lambda x: self._read(x[0], x[1], ws), todo))
                if self._cancelled():
                    raise Cancelled()
            return [self._judge(k, g, ws) for k, g in zip(keys, ids, strict=True)]

        return groups

    def _recall(self, keys: list[str]) -> None:
        missing = [k for k in keys if k not in self._known]
        if not missing:
            return
        stmt = (
            select(LibraryResult)
            .where(LibraryResult.key.in_(missing), LibraryResult.prompt_digest == ARRANGE.digest)
            .order_by(LibraryResult.created_at)
        )
        if self._send:  # another model is another opinion: choosing one means asking it
            stmt = stmt.where(LibraryResult.model == self._model)
        with self._sessions() as db:
            for r in db.scalars(stmt):
                self._known[r.key] = (list(r.items), r.output)

    def _judge(self, key: str, ids: list[int], ws: Sequence[topics.Wording]) -> topics.Judgement | None:
        known = self._known.get(key)
        if known is None:
            return None
        self.used.add(key)
        items, output = known
        numbers = _numbers(items, ids, ws)
        j = topics.check(output, ws, numbers, self._names)
        if j is None:
            return None
        unread = [i for i in ids if i not in set(numbers.values())]
        if unread:
            j.topics += topics.by_rules(ws, unread)
        return j

    def _usable(
        self, output: Any, keys: list[str | None], ids: list[int], ws: Sequence[topics.Wording]
    ) -> bool:
        """Only what can be read back is kept: a reply that breaks the reading would break it every time."""
        try:
            return topics.check(output, ws, _numbers(keys, ids, ws), self._names) is not None
        except Exception as exc:  # a shape nobody thought of
            logger.warning("a reply about past answers could not be read: %s", type(exc).__name__)
            return False

    def _read(self, key: str, ids: list[int], ws: Sequence[topics.Wording]) -> None:
        if self.stopped or self._cancelled():
            return
        try:
            self._send_group(key, ids, ws)
            self._failures = 0
        except Cancelled:
            return
        except BudgetExceeded as exc:
            self.stopped = exc.code
        except ProviderUnavailable:
            self.stopped = "provider_unavailable"
        except ProcessingDenied as exc:
            # Something changed since it was checked (a hold, a stopped import, AI turned off).
            self.stats["groups_denied"] += 1
            logger.warning("a group of past answers was not sent", extra={"decision": str(exc.decision_id)})
        except ProviderError as exc:
            self.stats["groups_failed"] += 1
            with self._lock:
                self._failures += 1
                if exc.code in FATAL:
                    self.stopped = exc.code
                elif self._failures >= GIVE_UP_AFTER:
                    self.stopped = "repeated_failures"
        finally:
            with self._lock:
                self._done += 1
                done, total = self._done, self._total
            self._progress(done, total)

    def _send_group(self, key: str, ids: list[int], ws: Sequence[topics.Wording]) -> None:
        assert self._gateway is not None and self._dest is not None
        readable = [i for i in ids if ws[i].key in self._items]
        if not readable:
            return
        seen = list(ws)
        refs: dict[str, uuid.UUID] = {}
        for i in readable:
            _, qid, question = self._items[ws[i].key]
            seen[i] = replace(ws[i], question=question)
            refs.setdefault(question, qid)
        items: list[Item] = []
        keys: list[str | None] = []
        for _, at, text in topics.layout(seen, readable):
            items.append(Ref("question", refs[text]) if at is None else self._items[ws[at].key][0])
            keys.append(None if at is None else ws[at].key)
        reply = self._gateway.invoke(
            workload=Workload.NORMALIZATION,
            destination_id=self._dest,
            items=items,
            prompt_id=ARRANGE.id,
            caller_ref=f"library:{self._run_id}",
            max_attempts=ATTEMPTS,
            max_output_tokens=MAX_OUTPUT,
            effort=EFFORT,
            run_id=self._run_id,
            cancelled=self._cancelled,
        )
        output = _without_nul(reply.output)
        usable = self._usable(output, keys, ids, ws)
        with self._lock:
            self.stats["requests"] += 1
            self.stats["input_tokens"] += reply.input_tokens or 0
            self.stats["output_tokens"] += reply.output_tokens or 0
            if usable:
                self._known[key] = (keys, output)
        if not usable:  # not stored, so the next analysis asks again
            self.stats["groups_unusable"] += 1
            return
        with self._sessions() as db:
            db.execute(
                insert(LibraryResult)
                .values(
                    id=uuid7(),
                    key=key,
                    prompt_id=ARRANGE.id,
                    prompt_digest=ARRANGE.digest,
                    model=self._model,
                    items=keys,
                    output=output,
                    run_id=self._run_id,
                )
                .on_conflict_do_nothing()
            )
            db.commit()


def _without_nul(x: Any) -> Any:
    """The database can't hold this character, and no sentence needs it."""
    if isinstance(x, str):
        return x.replace("\x00", "")
    if isinstance(x, Mapping):
        return {_without_nul(k): _without_nul(v) for k, v in x.items()}
    return [_without_nul(v) for v in x] if isinstance(x, list) else x


def _group_key(group: Sequence[topics.Wording]) -> str:
    """Identifies a group by what it says, not by how often or by whom it was used."""
    body: Mapping[str, Any] = {"wordings": sorted((w.key, w.question) for w in group)}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _numbers(items: Sequence[str | None], ids: list[int], ws: Sequence[topics.Wording]) -> dict[int, int]:
    """Which wording each item number of a request stood for."""
    by_key = {ws[i].key: i for i in ids}
    return {n: by_key[k] for n, k in enumerate(items, 1) if k in by_key}
