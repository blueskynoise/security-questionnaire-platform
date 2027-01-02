"""D27: the external-processing authorization boundary (docs/12 §9, 05 INV-20 to INV-27).

Policy correctness is tested separately from classification quality. Every check runs against a
recording provider (no network, no model). The "null classifier" is an answer that was classified and
carries no flags: it must never make anything eligible on its own.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from sqp.ai.gateway import AIGateway, ProviderUnavailable, UnknownPrompt
from sqp.ai.providers.base import _GATEWAY_TOKEN, OutboundItem, OutboundRequest, ProviderError, ProviderResult
from sqp.ai.providers.recording import RecordingProvider
from sqp.config import Environment
from sqp.models import (
    AIDestination,
    AnswerRestriction,
    AnswerVersion,
    Cluster,
    ClusterMember,
    Event,
    ImportBatch,
    NormalizationRun,
    Person,
    ProcessingDecision,
    Proposal,
    ProposalSource,
    Question,
    Questionnaire,
)
from sqp.processing import admin
from sqp.processing.boundary import (
    Derived,
    Excerpt,
    Metadata,
    Permit,
    ProcessingDenied,
    Prompt,
    Ref,
    authorize,
    filter_eligible,
    log_digest,
)
from sqp.processing.eligibility import (
    BaseRecord,
    DestinationGrant,
    DestinationState,
    Identifiers,
    ItemState,
    Mode,
    PolicyState,
    Reason,
    RecordAuth,
    Sensitivity,
    Snapshot,
    SourceAuth,
    Workload,
    evaluate,
)
from sqp.processing.identifiers import pseudonym
from tests.conftest import create_login_person, grant, login_ready, make_settings, new_client

N = Workload.NORMALIZATION
# Registered prompts: fixed text from code, one per workload. Callers can only name one of these.
PROMPTS = [Prompt(f"test.{wl.value}", wl, "Classify the statements.", "labels-v1") for wl in Workload]
P = "test.normalization"
SECRET_TEXT = "Legacy billing deployments are done manually over SSH by one engineer"
CUSTOMER = "Acme-Synth Corporation"


# --- Fixtures ------------------------------------------------------------------------------------------


@dataclass
class World:
    app: Any
    actor: uuid.UUID
    rec: RecordingProvider = field(default_factory=RecordingProvider)
    n: int = 0

    def db(self) -> Session:
        return self.app.state.sessionmaker()  # type: ignore[no-any-return]

    def gateway(
        self, providers: dict[str, Any] | None = None, settings_: Any = None, cache: Any = None
    ) -> AIGateway:
        return AIGateway(
            self.app.state.sessionmaker,
            settings_ or self.app.state.settings,
            providers if providers is not None else {"recording": self.rec},
            prompts=PROMPTS,
            cache=cache,
        )

    def _id(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n:05d}"

    def batch(self) -> uuid.UUID:
        with self.db() as db:
            b = ImportBatch(display_id=self._id("B"), label="Synthetic batch")
            db.add(b)
            db.commit()
            return b.id

    def questionnaire(self, batch: uuid.UUID | None, customer: str | None = CUSTOMER) -> uuid.UUID:
        with self.db() as db:
            qn = Questionnaire(
                display_id=self._id("QN"),
                title="Synthetic questionnaire",
                origin="historical" if batch else "live",
                customer_name=customer,
                batch_id=batch,
            )
            db.add(qn)
            db.commit()
            return qn.id

    def question(self, qn: uuid.UUID, text_: str = "Do you encrypt customer data at rest?") -> uuid.UUID:
        with self.db() as db:
            ordinal = (
                db.scalar(
                    select(Question.ordinal)
                    .where(Question.questionnaire_id == qn)
                    .order_by(Question.ordinal.desc())
                    .limit(1)
                )
                or 0
            ) + 1
            q = Question(display_id=self._id("Q"), questionnaire_id=qn, ordinal=ordinal, text=text_)
            db.add(q)
            db.commit()
            return q.id

    def answer(
        self,
        q: uuid.UUID,
        text_: str = "Yes, all customer data is encrypted at rest with AES-256.",
        flags: list[str] | None = None,
        classified: bool = True,
        manual: bool = False,
    ) -> uuid.UUID:
        with self.db() as db:
            version = (
                db.scalar(
                    select(AnswerVersion.version)
                    .where(AnswerVersion.question_id == q)
                    .order_by(AnswerVersion.version.desc())
                    .limit(1)
                )
                or 0
            ) + 1
            av = AnswerVersion(question_id=q, version=version, choice="Yes", text=text_, origin="historical")
            db.add(av)
            db.flush()
            if classified:
                db.add(
                    AnswerRestriction(
                        answer_version_id=av.id,
                        flags=flags or [],
                        cleared_flags=[],
                        manual="restricted" if manual else None,
                        restricted=bool(flags) or manual,
                        classifier_version="null-classifier",
                        content_digest="x",
                    )
                )
            db.commit()
            return av.id

    def source(
        self, batch_text: str = "Yes, all customer data is encrypted at rest with AES-256."
    ) -> dict[str, uuid.UUID]:
        b = self.batch()
        qn = self.questionnaire(b)
        q = self.question(qn)
        a = self.answer(q, batch_text)
        return {"batch": b, "qn": qn, "q": q, "a": a}

    def cluster(
        self, answers: list[uuid.UUID], leader: str = "Customer data is encrypted at rest"
    ) -> uuid.UUID:
        with self.db() as db:
            run = NormalizationRun(display_id=self._id("R"), engine_version="t", status="completed")
            db.add(run)
            db.flush()
            c = Cluster(
                run_id=run.id,
                ordinal=1,
                key="k",
                feature_vector={},
                member_count=len(answers),
                distinct_wordings=len(answers),
                occurrences=len(answers),
                questionnaire_family_count=1,
                leader_text=leader,
            )
            db.add(c)
            db.flush()
            for a in answers:
                db.add(
                    ClusterMember(cluster_id=c.id, answer_version_id=a, sentence_index=0, claim_text=leader)
                )
            db.commit()
            return c.id

    def proposal(
        self, answers: list[uuid.UUID], statement: str = "Customer data is encrypted at rest."
    ) -> uuid.UUID:
        with self.db() as db:
            p = Proposal(
                display_id=self._id("P"), key=self._id("k"), route="recurrence", proposed_statement=statement
            )
            db.add(p)
            db.flush()
            for a in answers:
                db.add(
                    ProposalSource(
                        proposal_id=p.id, answer_version_id=a, sentence_index=0, claim_text=statement
                    )
                )
            db.commit()
            return p.id

    def destination(
        self, provider: str = "recording", model: str = "test-model", cred: str | None = "env:SQP_AI_KEY_TEST"
    ) -> str:
        with self.db() as db:
            d = admin.save_destination(
                db,
                self.actor,
                destination_id=None,
                name=self._id("dest"),
                provider=provider,
                model=model,
                region="eu",
                retention_terms="zero retention",
                credential_ref=cred,
                status="enabled",
            )
            db.commit()
            return str(d.id)

    def policy(
        self, mode: Mode, dest: str | None = None, workloads: list[str] | None = None, **kw: Any
    ) -> None:
        with self.db() as db:
            admin.propose_policy(
                db,
                self.actor,
                admin.PolicyInput(
                    mode=mode, destinations={dest: workloads or [N.value]} if dest else {}, **kw
                ),
                confirm_expansion=True,
            )
            db.commit()

    def authorize_source(self, kind: str, sid: uuid.UUID, workloads: list[str] | None = None) -> None:
        with self.db() as db:
            admin.authorize_source(db, self.actor, kind, sid, workloads, "test", confirm=True)
            db.commit()

    def revoke_source(self, kind: str, sid: uuid.UUID) -> None:
        with self.db() as db:
            admin.revoke_source(db, self.actor, kind, sid, "test")
            db.commit()

    def hold(self, kind: str, sid: uuid.UUID, active: bool = True) -> None:
        with self.db() as db:
            admin.set_hold(db, self.actor, kind, sid, active, "test", confirm=True)
            db.commit()

    def authorize_record(self, kind: str, sid: uuid.UUID) -> None:
        with self.db() as db:
            admin.authorize_record(db, self.actor, kind, sid, confirm=True)
            db.commit()

    def send(self, dest: str, items: list[Any], **kw: Any) -> Any:
        workload = kw.pop("workload", N)
        return self.gateway().invoke(
            workload=workload,
            destination_id=dest,
            items=items,
            prompt_id=f"test.{Workload(workload).value}",
            **kw,
        )

    def denied(self, dest: str, items: list[Any], **kw: Any) -> set[str]:
        before = len(self.rec.requests)
        with pytest.raises(ProcessingDenied) as exc:
            self.send(dest, items, **kw)
        assert len(self.rec.requests) == before, "nothing may reach the provider on denial"
        reasons = set(exc.value.reasons)
        for i in exc.value.items:
            reasons.update(i.reasons)
        return reasons


@pytest.fixture
def w(app: Any, admin_client: Any) -> World:
    with app.state.sessionmaker() as db:
        actor = db.scalar(select(Person.id).where(Person.email == "admin@example.test"))
    return World(app=app, actor=actor)


def ready(w: World, mode: Mode = Mode.AUTHORIZED_SOURCES, **kw: Any) -> tuple[str, dict[str, uuid.UUID]]:
    """A destination authorized for normalization, and one authorized source with a null-classified answer."""
    dest = w.destination()
    w.policy(mode, dest, **kw)
    s = w.source()
    if mode is Mode.AUTHORIZED_SOURCES:
        w.authorize_source("import_batch", s["batch"])
    return dest, s


# --- Defaults, policy, provider and workload authorization ----------------------------------------------


def test_default_is_disabled_and_nothing_is_sent(w: World) -> None:
    dest = w.destination()
    s = w.source()
    w.authorize_source("import_batch", s["batch"])
    assert Reason.POLICY_MISSING in w.denied(dest, [Ref("answer_version", s["a"])])
    with w.db() as db:
        row = db.scalars(select(ProcessingDecision)).one()
        assert row.outcome == "denied" and row.policy_version is None


def test_disabled_mode_sends_nothing_even_with_every_other_authorization(w: World) -> None:
    dest, s = ready(w)
    w.send(dest, [Ref("answer_version", s["a"])])
    with w.db() as db:
        admin.suspend(db, w.actor, "incident")
        db.commit()
    assert Reason.PROCESSING_DISABLED in w.denied(dest, [Ref("answer_version", s["a"])])
    assert len(w.rec.requests) == 1


def test_a_configured_credential_authorizes_nothing(w: World) -> None:
    dest = w.destination(cred="env:SQP_AI_KEY_CONFIGURED")
    other = w.destination()
    w.policy(Mode.AUTHORIZED_SOURCES, other)  # policy authorizes a different destination only
    s = w.source()
    w.authorize_source("import_batch", s["batch"])
    assert Reason.DESTINATION_UNAUTHORIZED in w.denied(dest, [Ref("answer_version", s["a"])])


def test_missing_workload_authorization(w: World) -> None:
    dest, s = ready(w)
    assert Reason.WORKLOAD_UNAUTHORIZED in w.denied(
        dest, [Ref("answer_version", s["a"])], workload=Workload.EMBEDDINGS
    )


def test_missing_source_authorization(w: World) -> None:
    dest = w.destination()
    w.policy(Mode.AUTHORIZED_SOURCES, dest)
    s = w.source()
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(dest, [Ref("answer_version", s["a"])])
    w.authorize_source("import_batch", s["batch"])
    w.send(dest, [Ref("answer_version", s["a"])])
    assert len(w.rec.requests) == 1


def test_source_workload_scope(w: World) -> None:
    dest = w.destination()
    w.policy(Mode.AUTHORIZED_SOURCES, dest, workloads=[N.value, Workload.EMBEDDINGS.value])
    s = w.source()
    w.authorize_source("import_batch", s["batch"], workloads=[Workload.EMBEDDINGS.value])
    assert Reason.SOURCE_WORKLOAD in w.denied(dest, [Ref("answer_version", s["a"])])
    w.send(dest, [Ref("answer_version", s["a"])], workload=Workload.EMBEDDINGS)


def test_unknown_destination_and_disabled_destination(w: World) -> None:
    dest, s = ready(w)
    assert Reason.DESTINATION_UNKNOWN in w.denied(str(uuid.uuid4()), [Ref("answer_version", s["a"])])
    with w.db() as db:
        admin.save_destination(
            db,
            w.actor,
            destination_id=uuid.UUID(dest),
            name="x",
            provider="recording",
            model="test-model",
            region="eu",
            retention_terms="zero retention",
            credential_ref="env:SQP_AI_KEY_TEST",
            status="disabled",
        )
        db.commit()
    reasons = w.denied(dest, [Ref("answer_version", s["a"])])
    assert Reason.DESTINATION_DISABLED in reasons


def test_destination_configuration_change_lapses_authorization(w: World) -> None:
    dest, s = ready(w)
    w.send(dest, [Ref("answer_version", s["a"])])
    with w.db() as db:
        admin.save_destination(
            db,
            w.actor,
            destination_id=uuid.UUID(dest),
            name="renamed",
            provider="recording",
            model="another-model",
            region="eu",
            retention_terms="zero retention",
            credential_ref="env:SQP_AI_KEY_TEST",
            status="enabled",
        )
        db.commit()
    assert Reason.DESTINATION_CONFIG_CHANGED in w.denied(dest, [Ref("answer_version", s["a"])])
    # Re-authorizing the new configuration is an expansion that must be confirmed.
    with w.db() as db, pytest.raises(admin.AdminError) as exc:
        admin.propose_policy(
            db,
            w.actor,
            admin.PolicyInput(mode=Mode.AUTHORIZED_SOURCES, destinations={dest: [N.value]}),
            confirm_expansion=False,
        )
    assert f"destination:{dest}:configuration_reauthorized" in exc.value.details["expansions"]
    w.policy(Mode.AUTHORIZED_SOURCES, dest)
    w.send(dest, [Ref("answer_version", s["a"])])
    assert len(w.rec.requests) == 2


def test_credential_reference_change_also_lapses_authorization(w: World) -> None:
    dest, s = ready(w)
    with w.db() as db:
        admin.save_destination(
            db,
            w.actor,
            destination_id=uuid.UUID(dest),
            name="d",
            provider="recording",
            model="test-model",
            region="eu",
            retention_terms="zero retention",
            credential_ref="env:SQP_AI_KEY_OTHER",
            status="enabled",
        )
        db.commit()
    assert Reason.DESTINATION_CONFIG_CHANGED in w.denied(dest, [Ref("answer_version", s["a"])])


# --- Classification never authorizes ------------------------------------------------------------------


def test_null_classifier_never_authorizes_in_explicit_records_mode(w: World) -> None:
    dest, s = ready(w, Mode.EXPLICIT_RECORDS)
    # Classified, no flags, from a batch that is even source-authorized: still not individually authorized.
    w.authorize_source("import_batch", s["batch"])
    assert Reason.RECORD_UNAUTHORIZED in w.denied(dest, [Ref("answer_version", s["a"])])
    w.authorize_record("answer_version", s["a"])
    w.send(dest, [Ref("answer_version", s["a"])])


def test_null_classifier_never_authorizes_in_authorized_sources_mode(w: World) -> None:
    dest = w.destination()
    w.policy(Mode.AUTHORIZED_SOURCES, dest, sensitivity=Sensitivity.NOT_APPLIED)
    s = w.source()
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(dest, [Ref("answer_version", s["a"])])


def test_flagged_and_unclassified_answers_are_withheld_by_default(w: World) -> None:
    dest, s = ready(w)
    flagged = w.answer(s["q"], SECRET_TEXT, flags=["possible_gap"])
    unclassified = w.answer(w.question(s["qn"]), "Something", classified=False)
    assert Reason.SENSITIVITY_WITHHELD in w.denied(dest, [Ref("answer_version", flagged)])
    assert Reason.UNCLASSIFIED in w.denied(dest, [Ref("answer_version", unclassified)])


def test_not_applied_sensitivity_still_requires_source_authorization(w: World) -> None:
    dest, s = ready(w, sensitivity=Sensitivity.NOT_APPLIED)
    flagged = w.answer(s["q"], SECRET_TEXT, flags=["possible_gap"])
    w.send(dest, [Ref("answer_version", flagged)])  # the organization authorized confidential content
    other = w.source()  # unauthorized source, no flags
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(dest, [Ref("answer_version", other["a"])])


def test_manual_restriction_blocks_in_every_mode(w: World) -> None:
    dest, s = ready(w, sensitivity=Sensitivity.NOT_APPLIED)
    marked = w.answer(s["q"], SECRET_TEXT, manual=True)
    assert Reason.ACCESS_RESTRICTED in w.denied(dest, [Ref("answer_version", marked)])
    w.authorize_record("answer_version", marked)
    w.policy(Mode.EXPLICIT_RECORDS, dest)
    assert Reason.ACCESS_RESTRICTED in w.denied(dest, [Ref("answer_version", marked)])


# --- Inheritance and explicit restrictions --------------------------------------------------------------


@pytest.mark.parametrize("level", ["import_batch", "questionnaire", "question", "answer_version"])
def test_holds_at_every_level_override_inherited_authorization(w: World, level: str) -> None:
    dest, s = ready(w)
    subject = {
        "import_batch": s["batch"],
        "questionnaire": s["qn"],
        "question": s["q"],
        "answer_version": s["a"],
    }
    w.hold(level, subject[level])
    assert Reason.HELD in w.denied(dest, [Ref("answer_version", s["a"])])
    w.hold(level, subject[level], active=False)
    w.send(dest, [Ref("answer_version", s["a"])])


def test_questionnaire_revocation_overrides_batch_authorization(w: World) -> None:
    dest, s = ready(w)
    w.revoke_source("questionnaire", s["qn"])
    assert Reason.SOURCE_REVOKED in w.denied(dest, [Ref("answer_version", s["a"])])


def test_inherited_questionnaire_authorization_does_not_override_batch_revocation(w: World) -> None:
    dest, s = ready(w)
    w.revoke_source("import_batch", s["batch"])
    w.authorize_source("questionnaire", s["qn"])
    assert Reason.SOURCE_REVOKED in w.denied(dest, [Ref("answer_version", s["a"])])


def test_live_questionnaire_is_authorized_at_questionnaire_level(w: World) -> None:
    dest, _ = ready(w)
    qn = w.questionnaire(None)
    q = w.question(qn)
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(dest, [Ref("question", q)])
    w.authorize_source("questionnaire", qn)
    w.send(dest, [Ref("question", q)])


def test_bulk_batch_authorization_covers_every_record_without_per_record_approval(w: World) -> None:
    dest, s = ready(w)
    answers = [w.answer(w.question(s["qn"], f"Question {i}?"), f"Answer {i}.") for i in range(25)]
    w.send(dest, [Ref("answer_version", a) for a in answers])
    assert len(w.rec.requests[-1].items) == 25


# --- Every model input must be eligible -----------------------------------------------------------------


def test_mixed_eligibility_cluster_is_denied_but_an_eligible_subset_may_be_sent(w: World) -> None:
    dest, s = ready(w)
    other = w.source("Encryption at rest is enabled for every datastore.")  # unauthorized source
    third = w.answer(w.question(s["qn"]), "Data at rest is encrypted.")
    c = w.cluster([s["a"], other["a"], third])
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(dest, [Ref("cluster", c)])
    members = [Ref("answer_version", a) for a in (s["a"], other["a"], third)]
    with w.db() as db:
        checked = filter_eligible(db, w.app.state.settings, workload=N, destination_id=dest, items=members)
    eligible = [item for item, d in checked if d.eligible]
    assert eligible == [members[0], members[2]]
    w.send(dest, eligible)
    sent = w.rec.sent_texts
    assert not any("every datastore" in t for t in sent)
    # The cluster's leader text derives from every member, so it may not ride along as Derived either.
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(
        dest, [Derived("Customer data is encrypted at rest", tuple(members))]
    )


def test_derived_statement_with_restricted_provenance_is_denied(w: World) -> None:
    dest, s = ready(w)
    held = w.answer(w.question(s["qn"]), "We encrypt backups.")
    w.hold("answer_version", held)
    summary = Derived(
        "Backups and data are encrypted.", (Ref("answer_version", s["a"]), Ref("answer_version", held))
    )
    assert Reason.HELD in w.denied(dest, [summary])
    assert Reason.PROVENANCE_MISSING in w.denied(dest, [Derived("Unsourced model output", ())])
    w.send(dest, [Derived("Data is encrypted.", (Ref("answer_version", s["a"]),))])


def test_proposal_inherits_every_source_and_its_own_holds(w: World) -> None:
    dest, s = ready(w)
    other = w.source()
    p = w.proposal([s["a"], other["a"]])
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(dest, [Ref("proposal", p)])
    ok = w.proposal([s["a"]])
    w.send(dest, [Ref("proposal", ok)])
    w.hold("proposal", ok)
    assert Reason.HELD in w.denied(dest, [Ref("proposal", ok)])
    empty = w.proposal([])
    assert Reason.PROVENANCE_MISSING in w.denied(dest, [Ref("proposal", empty)])


def test_cluster_hold_and_anchor_comparison_need_both_sides(w: World) -> None:
    dest, s = ready(w)
    a2 = w.answer(w.question(s["qn"]), "All data at rest is encrypted.")
    c1, c2 = w.cluster([s["a"]]), w.cluster([a2], "All data at rest is encrypted")
    w.send(dest, [Ref("cluster", c1), Ref("cluster", c2)])  # an anchor comparison is an ordinary call
    w.hold("cluster", c2)
    assert Reason.HELD in w.denied(dest, [Ref("cluster", c1), Ref("cluster", c2)])


def test_excerpts_must_be_verbatim_and_metadata_is_allow_listed(w: World) -> None:
    dest, s = ready(w)
    w.send(dest, [Excerpt(Ref("answer_version", s["a"]), "encrypted at rest")])
    assert Reason.EXCERPT_MISMATCH in w.denied(
        dest, [Excerpt(Ref("answer_version", s["a"]), "not in the answer")]
    )
    w.send(dest, [Metadata(s["qn"], "title")])
    assert Reason.METADATA_FIELD in w.denied(dest, [Metadata(s["qn"], "nda_in_place")])
    other = w.source()
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(dest, [Metadata(other["qn"], "title")])


def test_one_ineligible_item_denies_the_whole_request(w: World) -> None:
    dest, s = ready(w)
    other = w.source()
    assert Reason.ITEMS_INELIGIBLE in w.denied(
        dest, [Ref("answer_version", s["a"]), Ref("question", other["q"])]
    )


def test_explicit_record_authorization_is_bound_to_content(w: World) -> None:
    dest, s = ready(w, Mode.EXPLICIT_RECORDS)
    w.authorize_record("question", s["q"])
    w.send(dest, [Ref("question", s["q"])])
    with w.db() as db:
        db.get(Question, s["q"]).text = "Do you encrypt customer data at rest and in transit?"  # type: ignore[union-attr]
        db.commit()
    assert Reason.RECORD_CHANGED in w.denied(dest, [Ref("question", s["q"])])
    # Metadata needs the questionnaire's own record authorization.
    assert Reason.RECORD_UNAUTHORIZED in w.denied(dest, [Metadata(s["qn"], "title")])
    w.authorize_record("questionnaire", s["qn"])
    w.send(dest, [Metadata(s["qn"], "title")])


def test_missing_records_fail_closed(w: World) -> None:
    dest, _ = ready(w)
    for item in (
        Ref("answer_version", uuid.uuid4()),
        Ref("question", uuid.uuid4()),
        Ref("proposal", uuid.uuid4()),
        Ref("cluster", uuid.uuid4()),
        Metadata(uuid.uuid4(), "title"),
    ):
        assert Reason.RECORD_MISSING in w.denied(dest, [item])
    assert Reason.NO_ITEMS in w.denied(dest, [])


# --- Transmission-time enforcement --------------------------------------------------------------------


def test_authorization_change_while_a_job_is_queued(w: World) -> None:
    dest, s = ready(w)
    # A job is "enqueued" with its items; before it runs, the source is revoked.
    job_items = [Ref("answer_version", s["a"])]
    w.revoke_source("import_batch", s["batch"])
    assert Reason.SOURCE_REVOKED in w.denied(dest, job_items, caller_ref="job:42")


def test_authorization_change_before_a_retry_stops_the_retry(w: World) -> None:
    dest, s = ready(w)

    def change(call: int) -> None:
        if call == 1:
            w.hold("answer_version", s["a"])

    w.rec = RecordingProvider(failures=1, before_call=change)
    with pytest.raises(ProcessingDenied):
        w.send(dest, [Ref("answer_version", s["a"])], max_attempts=3)
    assert w.rec.calls == 1
    with w.db() as db:
        rows = db.scalars(select(ProcessingDecision).order_by(ProcessingDecision.attempt)).all()
        assert [(r.attempt, r.outcome) for r in rows] == [(1, "allowed"), (2, "denied")]


def test_policy_suspension_before_a_retry_stops_the_retry(w: World) -> None:
    dest, s = ready(w)

    def change(call: int) -> None:
        with w.db() as db:
            admin.suspend(db, w.actor, "stop")
            db.commit()

    w.rec = RecordingProvider(failures=5, before_call=change)
    with pytest.raises(ProcessingDenied) as exc:
        w.send(dest, [Ref("answer_version", s["a"])], max_attempts=5)
    assert "processing_disabled" in exc.value.reasons and w.rec.calls == 1


def test_retry_succeeds_when_still_authorized_and_each_attempt_is_logged(w: World) -> None:
    dest, s = ready(w)
    w.rec = RecordingProvider(failures=2)
    w.send(dest, [Ref("answer_version", s["a"])], max_attempts=3)
    with w.db() as db:
        assert [
            r.attempt for r in db.scalars(select(ProcessingDecision).order_by(ProcessingDecision.attempt))
        ] == [1, 2, 3]


def test_cache_is_consulted_only_after_authorization(w: World) -> None:
    dest, s = ready(w)

    class Cache:
        def __init__(self) -> None:
            self.store: dict[str, ProviderResult] = {}
            self.gets = 0

        def get(self, key: str) -> ProviderResult | None:
            self.gets += 1
            return self.store.get(key)

        def put(self, key: str, result: ProviderResult) -> None:
            self.store[key] = result

    cache = Cache()
    gw = w.gateway(cache=cache)
    gw.invoke(workload=N, destination_id=dest, items=[Ref("answer_version", s["a"])], prompt_id=P)
    hit = gw.invoke(workload=N, destination_id=dest, items=[Ref("answer_version", s["a"])], prompt_id=P)
    assert len(w.rec.requests) == 1 and cache.gets == 2
    assert hit.provenance == (Ref("answer_version", s["a"]),), (
        "a cached hit carries the current request's inputs"
    )
    assert all(not r.provenance for r in cache.store.values()), "the cache stores no provenance of its own"
    w.hold("answer_version", s["a"])
    with pytest.raises(ProcessingDenied):
        gw.invoke(workload=N, destination_id=dest, items=[Ref("answer_version", s["a"])], prompt_id=P)
    assert cache.gets == 2, "a cached result must not be served to an unauthorized call"


def test_unregistered_provider_sends_nothing(w: World) -> None:
    dest, s = ready(w)
    with pytest.raises(ProviderUnavailable):
        w.gateway(providers={}).invoke(
            workload=N, destination_id=dest, items=[Ref("answer_version", s["a"])], prompt_id=P
        )


# --- Customer identifiers -----------------------------------------------------------------------------


def test_known_customer_identifiers_are_pseudonymized_stably(w: World) -> None:
    dest, s = ready(w)
    a = w.answer(
        w.question(s["qn"]), f"For {CUSTOMER} we keep a dedicated key; acme-synth corporation agreed."
    )
    w.send(dest, [Ref("answer_version", a)])
    w.send(dest, [Ref("answer_version", a), Metadata(s["qn"], "customer_name")])
    texts = w.rec.sent_texts
    key = w.app.state.settings.encryption_key.get_secret_value().encode()
    alias = pseudonym(CUSTOMER, key)
    assert all(CUSTOMER.casefold() not in t.casefold() for t in texts)
    assert texts[0].count(alias) == 2 and texts[1] == texts[0] and texts[2] == alias


def test_original_identifiers_only_when_the_policy_allows(w: World) -> None:
    dest, s = ready(w, identifiers=Identifiers.ORIGINAL)
    a = w.answer(w.question(s["qn"]), f"{CUSTOMER} has a dedicated key.")
    w.send(dest, [Ref("answer_version", a)])
    assert CUSTOMER in w.rec.sent_texts[0]


# --- Alternative invocation paths ----------------------------------------------------------------------

SQP = Path(__file__).resolve().parents[1] / "sqp"
NETWORK_MODULES = (
    "httpx",
    "httpx2",
    "requests",
    "urllib.request",
    "http.client",
    "socket",
    "aiohttp",
    "anthropic",
    "openai",
    "urllib3",
)


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


def test_no_network_client_or_provider_import_outside_the_ai_package() -> None:
    for path in SQP.rglob("*.py"):
        rel = path.relative_to(SQP).as_posix()
        mods = _imports(path)
        if not rel.startswith("ai/providers/"):
            bad = {m for m in mods if any(m == n or m.startswith(n + ".") for n in NETWORK_MODULES)}
            assert not bad, (rel, bad)
        if not rel.startswith("ai/") and rel != "wiring.py":
            # Outside the AI package only the composition root may touch provider adapters. Generation, the
            # library and the API use the gateway, usage ledger and readiness, never an adapter
            # (pyproject contracts).
            adapters = {m for m in mods if m.startswith("sqp.ai.providers") and m != "sqp.ai.providers.base"}
            assert not adapters, rel  # base holds only the shared request/result/error types
            assert not (
                {m for m in mods if m.startswith("sqp.ai")}
                and not rel.startswith(("generation/", "library/", "api/routes/"))
            ), rel


def test_permits_and_requests_cannot_be_forged(w: World) -> None:
    with pytest.raises(TypeError):
        Permit(
            decision_id=uuid.uuid4(),
            workload=N,
            destination_id="d",
            provider="recording",
            model="m",
            policy_version=1,
            identifiers=Identifiers.ORIGINAL,
            items=(),
            attempt=1,
            prompt=PROMPTS[0],
        )
    dest, s = ready(w)
    with w.db() as db:
        permit = authorize(
            db,
            w.app.state.settings,
            workload=N,
            destination_id=dest,
            items=[Ref("answer_version", s["a"])],
            prompt=PROMPTS[0],
        )
    with pytest.raises(TypeError):  # no gateway token
        OutboundRequest(permit, (OutboundItem("answer_version", str(s["a"]), "text"),))
    # A copy of a genuine permit with other items is not an issued permit.
    forged = dataclasses.replace(permit, items=())
    with pytest.raises(TypeError):
        OutboundRequest(forged, (), _token=_GATEWAY_TOKEN)
    # The prompt must match the workload; the caller reference is an identifier, not free text.
    with w.db() as db, pytest.raises(ValueError):
        authorize(
            db,
            w.app.state.settings,
            workload=Workload.GENERATION,
            destination_id=dest,
            items=[Ref("answer_version", s["a"])],
            prompt=PROMPTS[0],
        )
    with w.db() as db, pytest.raises(ValueError):
        authorize(
            db,
            w.app.state.settings,
            workload=N,
            destination_id=dest,
            items=[Ref("answer_version", s["a"])],
            prompt=PROMPTS[0],
            caller_ref=SECRET_TEXT,
        )


# --- Logging and error handling -------------------------------------------------------------------------


def test_decisions_events_and_errors_contain_no_content(w: World) -> None:
    dest, s = ready(w)
    secret = w.answer(
        w.question(s["qn"], "Is anything deployed manually?"), SECRET_TEXT, flags=["possible_gap"]
    )
    try:
        w.send(dest, [Ref("answer_version", secret)])
    except ProcessingDenied as exc:
        assert SECRET_TEXT not in str(exc) and CUSTOMER not in str(exc)
    w.rec = RecordingProvider(failures=1)
    with pytest.raises(ProviderError):
        w.send(dest, [Ref("answer_version", s["a"]), Metadata(s["qn"], "customer_name")])
    w.send(dest, [Ref("answer_version", s["a"])])
    with w.db() as db:
        dumped = json.dumps(
            [
                {"r": d.reasons, "i": d.items, "c": d.caller_ref}
                for d in db.scalars(select(ProcessingDecision))
            ]
            + [{"t": e.type, "p": e.payload} for e in db.scalars(select(Event))]
        )
        types = {e.type for e in db.scalars(select(Event))}
    for needle in (SECRET_TEXT, CUSTOMER, "encrypted at rest", "Is anything deployed"):
        assert needle not in dumped
    assert {
        "ai.call.failed",
        "ai.call.completed",
        "processing.policy_changed",
        "processing.source_authorized",
    } <= types


def test_authorization_history_is_append_only(w: World) -> None:
    dest, s = ready(w)
    w.send(dest, [Ref("answer_version", s["a"])])
    w.hold("answer_version", s["a"])
    w.authorize_record("answer_version", s["a"])
    with w.db() as db:  # every guarded table has rows, so row-level triggers have something to refuse
        for table in ("processing_holds", "processing_record_authorizations", "processing_decisions"):
            assert db.scalar(text(f"select count(*) from {table}"))
    for sql in (
        "update processing_decisions set outcome = 'denied'",
        "update processing_source_authorizations set status = 'revoked'",
        "update processing_policies set mode = 'authorized_sources'",
        "delete from processing_policies",
        "delete from processing_decisions",
        "delete from processing_holds",
        "delete from processing_record_authorizations",
        "truncate processing_source_authorizations",
        "truncate processing_policies",
        "truncate processing_decisions",
    ):
        with w.db() as db, pytest.raises(DBAPIError):
            db.execute(text(sql))


# --- Synthetic and production isolation ---------------------------------------------------------------


def test_environment_mismatch_denies(w: World) -> None:
    dest, s = ready(w)
    demo = make_settings(str(w.app.state.settings.database_url), environment=Environment.DEMO)
    with pytest.raises(ProcessingDenied) as exc:
        w.gateway(settings_=demo).invoke(
            workload=N, destination_id=dest, items=[Ref("answer_version", s["a"])], prompt_id=P
        )
    assert "environment_mismatch" in exc.value.reasons and not w.rec.requests


# --- Administration -----------------------------------------------------------------------------------


def test_expansion_needs_confirmation_and_restriction_is_immediate(w: World) -> None:
    dest = w.destination()
    with w.db() as db, pytest.raises(admin.AdminError) as exc:
        admin.propose_policy(
            db,
            w.actor,
            admin.PolicyInput(mode=Mode.AUTHORIZED_SOURCES, destinations={dest: [N.value]}),
            confirm_expansion=False,
        )
    assert exc.value.code == "expansion_requires_confirmation"
    assert "mode:disabled->authorized_sources" in exc.value.details["expansions"]
    w.policy(Mode.AUTHORIZED_SOURCES, dest)
    with w.db() as db:  # removing the destination is a restriction: no confirmation, effective at once
        row = admin.propose_policy(
            db, w.actor, admin.PolicyInput(mode=Mode.AUTHORIZED_SOURCES), confirm_expansion=False
        )
        db.commit()
        assert row.status == "active" and row.change == "restriction" and row.effective_at is not None
        assert row.previous_version == 1 and row.version == 2
    for call in (
        lambda db: admin.authorize_source(db, w.actor, "import_batch", w.batch(), None, None, confirm=False),
        lambda db: admin.set_hold(db, w.actor, "import_batch", w.batch(), False, None, confirm=False),
    ):
        with w.db() as db, pytest.raises(admin.AdminError):
            call(db)


def test_classifier_cannot_be_turned_into_authorization_by_policy_options() -> None:
    old = admin._values(None)
    exp, _ = admin.classify(old, {**old, "sensitivity": Sensitivity.NOT_APPLIED})
    assert exp == ["sensitivity:not_applied"]
    exp, res = admin.classify({**old, "dual_approval": True}, old)
    assert exp == ["dual_approval:false"] and not res


def test_processing_api_dual_approval_and_grants(app: Any, admin_client: Any) -> None:
    c = admin_client
    assert c.get("/api/processing/policy").status_code == 403  # admin role alone is not enough
    assert c.post("/api/processing/suspend", json={}).status_code == 200  # restricting needs no grant
    grant(c, processing=True)
    dest = c.post(
        "/api/processing/destinations", json={"name": "d", "provider": "recording", "model": "m"}
    ).json()["id"]
    body = {"mode": "authorized_sources", "destinations": {dest: ["normalization"]}}
    r = c.post("/api/processing/policy", json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "expansion_requires_confirmation"
    r = c.post("/api/processing/policy", json={**body, "confirm_expansion": True})
    assert r.status_code == 201 and r.json()["status"] == "active"
    # Turning dual approval on is a restriction: effective at once.
    r = c.post("/api/processing/policy", json={**body, "dual_approval": True})
    assert r.status_code == 201 and r.json()["status"] == "active"
    # An expansion now waits for a second person.
    expand = {
        **body,
        "dual_approval": True,
        "destinations": {dest: ["normalization", "embeddings"]},
        "confirm_expansion": True,
    }
    pending = c.post("/api/processing/policy", json=expand).json()
    assert pending["status"] == "pending"
    assert c.get("/api/processing/policy").json()["current"]["version"] == pending["previous_version"]
    r = c.post(f"/api/processing/policy/{pending['version']}/approve")
    assert r.status_code == 403 and r.json()["error"]["code"] == "second_approver_required"
    pid = create_login_person(c, "second@example.test", ["compliance"], password="another reviewer pass 1")
    grant(c, pid, processing=True)
    c2 = new_client(app)
    login_ready(c2, "second@example.test", "another reviewer pass 1")
    # A grant made after the proposal does not count: the approver cannot be created for the occasion.
    r = c2.post(f"/api/processing/policy/{pending['version']}/approve")
    assert r.status_code == 403 and r.json()["error"]["code"] == "approver_grant_too_recent"
    # The same expansion proposed again, now that the second person already holds the grant, can be approved.
    pending = c.post("/api/processing/policy", json=expand).json()
    assert pending["status"] == "pending"
    r = c2.post(f"/api/processing/policy/{pending['version']}/approve")
    assert r.status_code == 200 and r.json()["status"] == "active" and r.json()["approved_by"] == pid
    # Turning dual approval off is an expansion, so it is pending too; a restriction meanwhile makes it stale.
    off = c.post(
        "/api/processing/policy", json={**body, "dual_approval": False, "confirm_expansion": True}
    ).json()
    assert off["status"] == "pending"
    assert c.post("/api/processing/suspend", json={"note": "incident"}).status_code == 200
    r = c2.post(f"/api/processing/policy/{off['version']}/approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "policy_stale"
    assert c.get("/api/processing/policy").json()["effective_mode"] == "disabled"


def test_destination_configuration_requires_admin_and_holds_require_curation(
    app: Any, admin_client: Any
) -> None:
    c = admin_client
    pid = create_login_person(c, "reviewer@example.test", ["compliance"], password="steady pine lantern 123")
    grant(c, pid, curation=False, processing=True)
    c2 = new_client(app)
    login_ready(c2, "reviewer@example.test", "steady pine lantern 123")
    assert (
        c2.post("/api/processing/destinations", json={"name": "d", "provider": "p", "model": "m"}).status_code
        == 403
    )
    hold = {"subject_kind": "import_batch", "subject_id": str(uuid.uuid4())}
    assert c2.post("/api/processing/holds", json=hold).status_code == 403
    grant(c, pid, curation=True, processing=True)
    assert c2.post("/api/processing/holds", json=hold).status_code == 404  # authorized; subject unknown


def test_decision_reasons_about_classification_are_redacted_without_restricted_access(w: World) -> None:
    c = w.app
    dest, s = ready(w)
    flagged = w.answer(s["q"], SECRET_TEXT, flags=["possible_gap"])
    w.denied(dest, [Ref("answer_version", flagged)])
    client = new_client(c)
    from tests.conftest import ADMIN_PASSWORD, login

    login(client, "admin@example.test", ADMIN_PASSWORD)
    grant(client, processing=True, restricted=False)
    items = client.get("/api/processing/decisions").json()[0]["items"]
    assert items[0]["reasons"] == ["withheld"]
    grant(client, processing=True, restricted=True)
    items = client.get("/api/processing/decisions").json()[0]["items"]
    assert items[0]["reasons"] == ["sensitivity_withheld"]


# --- The pure function, property-tested ------------------------------------------------------------------


def _rare() -> Any:
    return st.integers(0, 7).map(lambda x: x == 0)  # each perturbation applies about 1 time in 8


@st.composite
def snapshots(draw: Any) -> Snapshot:
    """Start from a fully authorized request, then apply random perturbations, so that both allowed and
    denied outcomes are well represented (checked by `test_property_generator_covers_both_outcomes`)."""
    mode = draw(st.sampled_from([Mode.AUTHORIZED_SOURCES, Mode.EXPLICIT_RECORDS, Mode.DISABLED]))
    sens = draw(st.sampled_from(list(Sensitivity)))
    workload = draw(st.sampled_from([w.value for w in Workload]))
    other = next(w.value for w in Workload if w.value != workload)
    bases = []
    for i in range(draw(st.integers(1, 4))):
        qn, batch = draw(st.sampled_from(["q1", "q2"])), draw(st.sampled_from(["b1", "b2", None]))
        kind = draw(st.sampled_from(["answer_version", "question"]))
        flags: frozenset[str] | None = frozenset()
        if kind == "answer_version" and draw(_rare()):
            flags = draw(st.sampled_from([None, frozenset({"possible_gap"})]))
        lineage = ((kind, f"r{i}"), ("questionnaire", qn)) + ((("import_batch", batch),) if batch else ())
        bases.append(
            BaseRecord(
                kind, f"r{i}", None if draw(_rare()) else "h", lineage, qn, batch, flags, draw(_rare())
            )
        )
    all_subjects = sorted({x for b in bases for x in b.lineage})
    holds = frozenset(x for x in all_subjects if draw(_rare()))
    source_auths: dict[tuple[str, str], SourceAuth] = {}
    for subject in sorted(
        {("questionnaire", b.questionnaire_id) for b in bases if b.questionnaire_id}
        | {("import_batch", b.batch_id) for b in bases if b.batch_id}
    ):
        if draw(_rare()):
            continue  # absent
        workloads = (
            draw(st.sampled_from([None, frozenset({workload}), frozenset({other})]))
            if draw(_rare())
            else None
        )
        source_auths[subject] = SourceAuth(not draw(_rare()), workloads)
    record_auths = {
        (b.kind, b.id): RecordAuth(not draw(_rare()), "other" if draw(_rare()) else "h")
        for b in bases
        if not draw(_rare())
    }
    grant_workloads = frozenset({other} if draw(_rare()) else {workload, other})
    policy = (
        None
        if draw(_rare())
        else PolicyState(
            1,
            mode,
            sens,
            Identifiers.PSEUDONYMIZE,
            {} if draw(_rare()) else {"d": DestinationGrant(grant_workloads, "c")},
        )
    )
    return Snapshot(
        workload=workload,
        destination_id="d",
        environment_ok=not draw(_rare()),
        policy=policy,
        destination=None
        if draw(_rare())
        else DestinationState("d", not draw(_rare()), "x" if draw(_rare()) else "c"),
        items=(ItemState("derived", "x", "h", tuple(bases)),),
        holds=holds,
        source_auths=source_auths,
        record_auths=record_auths,
    )


def test_property_generator_covers_both_outcomes() -> None:
    from hypothesis import find

    assert find(
        snapshots(),
        lambda s: evaluate(s).allowed and s.policy is not None and s.policy.mode is Mode.AUTHORIZED_SOURCES,
    )
    assert find(
        snapshots(),
        lambda s: evaluate(s).allowed and s.policy is not None and s.policy.mode is Mode.EXPLICIT_RECORDS,
    )
    assert find(snapshots(), lambda s: not evaluate(s).allowed)


@settings(max_examples=400, deadline=None)
@given(snapshots())
def test_property_allowed_implies_every_authorization(s: Snapshot) -> None:
    d = evaluate(s)
    if not d.allowed:
        return
    p = s.policy
    assert p is not None and p.mode is not Mode.DISABLED and s.environment_ok
    assert s.destination is not None and s.destination.enabled
    g = p.destinations[s.destination_id]  # KeyError would mean an unauthorized destination was allowed
    assert s.workload in g.workloads and g.config_digest == s.destination.config_digest
    for b in s.items[0].bases:
        assert b.digest is not None and not b.manual_restricted
        assert not any(x in s.holds for x in b.lineage)
        if p.mode is Mode.EXPLICIT_RECORDS:
            ra = s.record_auths[(b.kind, b.id)]
            assert ra.authorized and ra.content_digest == b.digest
        else:
            keys = [("questionnaire", b.questionnaire_id), ("import_batch", b.batch_id)]
            auths = [a for k, i in keys if i is not None and (a := s.source_auths.get((k, i))) is not None]
            assert auths and all(a.authorized for a in auths)
            # Every level present bounds the workload (a narrower level is never widened by a broader one).
            assert all(a.workloads is None or s.workload in a.workloads for a in auths)
            if p.sensitivity is Sensitivity.WITHHOLD_FLAGGED and b.kind == "answer_version":
                assert b.flags == frozenset()


@settings(max_examples=200, deadline=None)
@given(snapshots())
def test_property_removing_all_flags_never_authorizes_without_authorization(s: Snapshot) -> None:
    """The null classifier: clearing every flag can only matter where an authorization already exists."""
    items = tuple(
        ItemState(
            i.kind,
            i.id,
            i.digest,
            tuple(
                BaseRecord(
                    b.kind,
                    b.id,
                    b.digest,
                    b.lineage,
                    b.questionnaire_id,
                    b.batch_id,
                    frozenset(),
                    b.manual_restricted,
                )
                for b in i.bases
            ),
        )
        for i in s.items
    )
    unflagged = Snapshot(**{**s.__dict__, "items": items})
    no_auth = Snapshot(**{**unflagged.__dict__, "source_auths": {}, "record_auths": {}})
    assert not evaluate(no_auth).allowed
    if s.policy is None or s.policy.mode is Mode.DISABLED:
        assert not evaluate(unflagged).allowed


# --- Regressions from the independent security review (docs/12 Appendix C) ---------------------------


def test_only_registered_prompts_can_be_sent(w: World) -> None:
    dest, s = ready(w)
    with pytest.raises(UnknownPrompt):
        w.gateway().invoke(
            workload=N, destination_id=dest, items=[Ref("answer_version", s["a"])], prompt_id="free text"
        )
    with pytest.raises(TypeError):  # no free-text system prompt parameter exists
        w.gateway().invoke(  # type: ignore[call-arg]
            workload=N, destination_id=dest, items=[Ref("answer_version", s["a"])], system=SECRET_TEXT
        )
    with pytest.raises(ValueError):  # a prompt registered for another workload
        w.gateway().invoke(
            workload=N,
            destination_id=dest,
            items=[Ref("answer_version", s["a"])],
            prompt_id="test.generation",
        )
    assert not w.rec.requests
    w.send(dest, [Ref("answer_version", s["a"])])
    req = w.rec.requests[-1]
    assert req.system == PROMPTS[0].text and req.permit.prompt.digest == PROMPTS[0].digest


def test_split_candidate_keeps_the_provenance_of_its_wording_source(w: World) -> None:
    dest, s = ready(w)
    restricted = w.source()  # not authorized
    p = w.proposal([s["a"]])
    with w.db() as db:
        prop = db.get(Proposal, p)
        assert prop is not None
        prop.wording_source_id = restricted["a"]  # the statement was worded from a source split away
        db.commit()
    assert Reason.SOURCE_UNAUTHORIZED in w.denied(dest, [Ref("proposal", p)])


def test_split_or_merged_candidate_inherits_parent_sources_and_holds(w: World) -> None:
    dest, s = ready(w)
    other = w.source()
    w.authorize_source("import_batch", other["batch"])
    parent = w.proposal([other["a"]])
    child = w.proposal([s["a"]])
    with w.db() as db:
        par, ch = db.get(Proposal, parent), db.get(Proposal, child)
        assert par is not None and ch is not None
        ch.derived_from = [par.display_id]
        db.commit()
    w.send(dest, [Ref("proposal", child)])
    w.hold("proposal", parent)
    assert Reason.HELD in w.denied(dest, [Ref("proposal", child)])
    w.hold("proposal", parent, active=False)
    w.revoke_source("import_batch", other["batch"])
    assert Reason.SOURCE_REVOKED in w.denied(dest, [Ref("proposal", child)])
    # An ancestor that cannot be resolved fails closed.
    with w.db() as db:
        ch = db.get(Proposal, child)
        assert ch is not None
        ch.derived_from = ["P-does-not-exist"]
        db.commit()
    assert Reason.RECORD_MISSING in w.denied(dest, [Ref("proposal", child)])


def test_narrower_questionnaire_authorization_limits_the_batch(w: World) -> None:
    dest = w.destination()
    w.policy(Mode.AUTHORIZED_SOURCES, dest, [N.value, Workload.EMBEDDINGS.value])
    s = w.source()
    w.authorize_source("import_batch", s["batch"])  # every workload
    w.authorize_source("questionnaire", s["qn"], [N.value])  # narrower
    w.send(dest, [Ref("answer_version", s["a"])])
    assert Reason.SOURCE_WORKLOAD in w.denied(
        dest, [Ref("answer_version", s["a"])], workload=Workload.EMBEDDINGS
    )


def test_revocations_restrict_in_every_mode(w: World) -> None:
    dest, s = ready(w, Mode.EXPLICIT_RECORDS)
    w.authorize_record("answer_version", s["a"])
    w.send(dest, [Ref("answer_version", s["a"])])
    w.revoke_source("import_batch", s["batch"])
    assert Reason.SOURCE_REVOKED in w.denied(dest, [Ref("answer_version", s["a"])])

    dest2, s2 = ready(w)
    w.send(dest2, [Ref("answer_version", s2["a"])])
    with w.db() as db:
        admin.authorize_record(db, w.actor, "answer_version", s2["a"], confirm=True)
        admin.revoke_record(db, w.actor, "answer_version", s2["a"])
        db.commit()
    assert Reason.RECORD_REVOKED in w.denied(dest2, [Ref("answer_version", s2["a"])])


def test_any_change_of_processing_mode_is_an_expansion() -> None:
    def values(mode: Mode) -> dict[str, Any]:
        return {**admin._values(None), "mode": mode}

    e, src, off = Mode.EXPLICIT_RECORDS, Mode.AUTHORIZED_SOURCES, Mode.DISABLED
    assert admin.classify(values(e), values(src))[0]
    assert admin.classify(values(src), values(e))[0]
    expansions, restrictions = admin.classify(values(src), values(off))
    assert not expansions and restrictions


def test_candidate_flags_and_edited_text_are_respected(w: World) -> None:
    dest, s = ready(w)
    p = w.proposal([s["a"]])
    w.send(dest, [Ref("proposal", p)])
    with w.db() as db:
        prop = db.get(Proposal, p)
        assert prop is not None
        prop.flags = ["customer_commitment"]
        db.commit()
    assert Reason.SENSITIVITY_WITHHELD in w.denied(dest, [Ref("proposal", p)])
    with w.db() as db:
        prop = db.get(Proposal, p)
        assert prop is not None
        prop.flags = ["manual"]
        db.commit()
    assert Reason.ACCESS_RESTRICTED in w.denied(dest, [Ref("proposal", p)])

    dest2, s2 = ready(w, Mode.EXPLICIT_RECORDS)
    w.authorize_record("answer_version", s2["a"])
    p2 = w.proposal([s2["a"]])
    w.send(dest2, [Ref("proposal", p2)])
    with w.db() as db:
        prop = db.get(Proposal, p2)
        assert prop is not None
        prop.edited_statement = "Reviewer wording that nobody authorized individually."
        db.commit()
    assert Reason.TEXT_NOT_AUTHORIZED in w.denied(dest2, [Ref("proposal", p2)])


def test_re_enabling_a_destination_needs_reauthorization(w: World) -> None:
    dest, s = ready(w)

    def save(status: str) -> None:
        with w.db() as db:
            d = db.get(AIDestination, uuid.UUID(dest))
            assert d is not None
            admin.save_destination(
                db,
                w.actor,
                destination_id=d.id,
                name=d.name,
                provider=d.provider,
                model=d.model,
                region=d.region,
                retention_terms=d.retention_terms,
                credential_ref=d.credential_ref,
                status=status,
            )
            db.commit()

    save("disabled")
    assert Reason.DESTINATION_DISABLED in w.denied(dest, [Ref("answer_version", s["a"])])
    save("enabled")
    assert Reason.DESTINATION_CONFIG_CHANGED in w.denied(dest, [Ref("answer_version", s["a"])])


def test_derived_content_cannot_launder_non_allowlisted_metadata(w: World) -> None:
    dest, s = ready(w)
    item = Derived("Summary", (Ref("answer_version", s["a"]), Metadata(s["qn"], "nda_in_place")))
    assert Reason.METADATA_FIELD in w.denied(dest, [item])


def test_unclassified_placeholder_row_is_unclassified(w: World) -> None:
    dest, s = ready(w)
    a = w.answer(w.question(s["qn"]))
    with w.db() as db:
        row = db.scalars(select(AnswerRestriction).where(AnswerRestriction.answer_version_id == a)).one()
        row.classifier_version = None
        db.commit()
    assert Reason.UNCLASSIFIED in w.denied(dest, [Ref("answer_version", a)])


def test_decision_log_digests_are_keyed(w: World) -> None:
    import hashlib

    dest, s = ready(w)
    w.send(dest, [Ref("answer_version", s["a"])])
    with w.db() as db:
        row = db.scalars(select(ProcessingDecision)).one()
        av = db.get(AnswerVersion, s["a"])
        assert av is not None
    logged = row.items[0]["digest"]
    plain = hashlib.sha256(f"{av.choice}\n{av.text}".encode()).hexdigest()
    assert logged != plain and len(logged) == 64
    assert log_digest("x", w.app.state.settings) != hashlib.sha256(b"x").hexdigest()
    assert row.prompt_id == P and row.prompt_digest == PROMPTS[0].digest


def test_model_output_inherits_provenance_from_the_authorized_inputs(w: World) -> None:
    dest, s = ready(w)
    other = w.source()
    w.authorize_source("import_batch", other["batch"])
    result = w.send(dest, [Ref("answer_version", s["a"]), Ref("answer_version", other["a"])])
    assert result.provenance == (Ref("answer_version", s["a"]), Ref("answer_version", other["a"]))
    summary = result.derived("A model-written summary of both answers")
    w.send(dest, [summary])  # eligible exactly while every input is
    w.revoke_source("import_batch", other["batch"])
    assert Reason.SOURCE_REVOKED in w.denied(dest, [summary])
    # A summary of the summary still rests on the revoked source.
    assert Reason.SOURCE_REVOKED in w.denied(dest, [Derived("Shorter", (summary,))])
    with pytest.raises(ValueError):
        ProviderResult("not from the gateway").derived("x")


def test_emergency_restriction_needs_an_administrative_role_and_reversal_needs_the_grant(
    app: Any, admin_client: Any
) -> None:
    """12 §6: "no grant" means no processing-specific grant, never "any authenticated user"."""
    c = admin_client
    hold = {"subject_kind": "import_batch", "subject_id": str(uuid.uuid4())}
    revoke = {"subject_kind": "import_batch", "subject_id": str(uuid.uuid4())}
    for n, roles in enumerate([["viewer"], ["sme"], ["approver"], []]):
        email = f"restrict{n}@example.test"
        pid = create_login_person(c, email, roles, password="quiet harbour window 77")
        grant(c, pid, curation=False)
        other = new_client(app)
        login_ready(other, email, "quiet harbour window 77")
        assert other.post("/api/processing/suspend", json={}).status_code == 403, roles
        assert other.post("/api/processing/sources/revoke", json=revoke).status_code == 403, roles
        assert other.post("/api/processing/holds", json=hold).status_code == 403, roles
    # A compliance user without the processing grant can stop processing but cannot reverse a hold.
    pid = create_login_person(c, "officer@example.test", ["compliance"], password="quiet harbour window 77")
    grant(c, pid, curation=True, processing=False)
    officer = new_client(app)
    login_ready(officer, "officer@example.test", "quiet harbour window 77")
    assert officer.post("/api/processing/suspend", json={}).status_code == 200
    release = {**hold, "confirm": True}
    assert officer.post("/api/processing/holds/release", json=release).status_code == 403
