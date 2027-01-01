"""Semantic retrieval (D5, O5): ranking by meaning with a local embedding model, off unless enabled.

Most tests use a small deterministic stand-in for the model, so they check the product's own logic:
the ranking only orders, eligibility still decides, vectors are stored and reused, and customer names
never reach the model. The tests at the end run the real model and are skipped when its files are not
present (set SQP_TEST_EMBEDDING_MODEL to the directory `ops/fetch-embedding-model.py` filled).
All data is synthetic.
"""

from __future__ import annotations

import importlib.util
import math
import os
import re
import shutil
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from sqp.app import create_app
from sqp.cli import main as cli_main
from sqp.config import Settings, get_settings
from sqp.knowledge import embedding, semantic
from sqp.knowledge.embedding import EmbeddingUnavailable, OnnxEmbedder, Vectors
from sqp.models import KnowledgeEmbedding
from tests.conftest import make_settings
from tests.test_knowledge import approve, external, live_qn, mk, retrieve

ENCRYPTED = "Customer data is encrypted at rest with AES-256."
BACKUPS = "Backups are taken daily and restore tests run every quarter."
# A question about encryption that shares no word with ENCRYPTED.
REWORDED = "Is stored information scrambled with a cipher?"

CONCEPTS = [
    {"encrypt", "encrypted", "encryption", "scrambled", "cipher", "aes"},
    {"backup", "backups", "copies", "restore"},
    {"mfa", "factor", "authentication", "login"},
]


class FakeEmbedder:
    """Counts words per concept. Deterministic, and it records every text it is given."""

    dimensions = len(CONCEPTS) + 1

    def __init__(self, model_id: str = "fake-v1") -> None:
        self.model_id = model_id
        self.seen: list[tuple[bool, str]] = []

    def embed(self, texts: Sequence[str], *, query: bool = False) -> Vectors:
        rows = []
        for t in texts:
            self.seen.append((query, t))
            words = set(re.findall(r"[a-z0-9]+", t.lower()))
            v = [float(len(words & c)) for c in CONCEPTS] + [0.1]
            norm = math.sqrt(sum(x * x for x in v))
            rows.append([x / norm for x in v])
        return np.array(rows, dtype=np.float32)

    @property
    def statements(self) -> list[str]:
        return [t for is_query, t in self.seen if not is_query]


def turn_on(monkeypatch: Any, fake: FakeEmbedder | None = None) -> FakeEmbedder:
    fake = fake or FakeEmbedder()
    ranker = semantic.Ranker(fake)
    monkeypatch.setattr(semantic, "ranker", lambda settings: ranker)
    return fake


def rows(db: Session) -> int:
    db.rollback()
    return db.scalar(select(func.count()).select_from(KnowledgeEmbedding)) or 0


# ------------------------------------------------------------------------------------ off by default


def test_it_is_off_by_default_and_then_nothing_changes(
    admin_client: Any, db: Session, settings: Settings
) -> None:
    c = admin_client
    assert settings.semantic_retrieval is False and semantic.ranker(settings) is None
    item = external(c, ENCRYPTED)
    qn, _ = live_qn(c)
    found = retrieve(c, qn, "Is customer data encrypted at rest?")
    assert found["discovery"]["method"] == "lexical"
    assert [e["item_id"] for e in found["eligible"]] == [item["id"]]
    # Word overlap cannot find a question that shares no word with the statement.
    assert retrieve(c, qn, REWORDED)["eligible"] == []
    assert rows(db) == 0


# --------------------------------------------------------------------------------------- the ranking


def test_a_reworded_question_finds_the_statement_and_the_nearest_comes_first(
    admin_client: Any, monkeypatch: Any
) -> None:
    c = admin_client
    backups, encrypted = external(c, BACKUPS), external(c, ENCRYPTED)
    qn, _ = live_qn(c)
    turn_on(monkeypatch)
    found = retrieve(c, qn, REWORDED)
    assert found["discovery"]["method"] == "semantic"
    # Every approved item is a candidate, ordered by similarity.
    assert [e["item_id"] for e in found["eligible"]] == [encrypted["id"], backups["id"]]
    again = retrieve(c, qn, "Do you keep copies and test a restore?")
    assert again["eligible"][0]["item_id"] == backups["id"]
    # No question: the plain list, as before.
    assert retrieve(c, qn, "")["discovery"]["method"] == "lexical"


def test_eligibility_still_decides_what_is_offered(admin_client: Any, monkeypatch: Any) -> None:
    c = admin_client
    usable = external(c, ENCRYPTED)
    internal = approve(
        c,
        mk(
            c,
            "Encryption keys use AES and a cipher suite reviewed yearly.",
            applicability="general",
            disclosure="internal",
        ),
    )
    atlas = c.post("/api/scopes", json={"kind": "product", "name": "Atlas"}).json()["id"]
    scoped = approve(
        c,
        mk(
            c,
            "Atlas data is encrypted with a customer-managed cipher key.",
            applicability="scoped",
            scope_ids=[atlas],
            disclosure="external",
        ),
    )
    draft = mk(c, "Everything is scrambled with an unbreakable cipher.", disclosure="external")
    qn, _ = live_qn(c)
    turn_on(monkeypatch)
    found = retrieve(c, qn, REWORDED)
    assert [e["item_id"] for e in found["eligible"]] == [usable["id"]]
    reasons = {x["item_id"]: x["reasons"] for x in found["ineligible"]}
    assert reasons[internal["id"]] == ["not_external"]
    assert reasons[scoped["id"]] == ["questionnaire_scope_unknown"]
    # A draft is never a candidate, however close its wording.
    assert draft["id"] not in reasons and draft["id"] not in {e["item_id"] for e in found["eligible"]}


def test_a_close_word_match_keeps_a_place_when_meaning_ranks_it_low(
    admin_client: Any, db: Session, monkeypatch: Any
) -> None:
    """A short negative statement sits far from its question in meaning but shares its rare words."""
    from sqp.core.authz import Principal, Role
    from sqp.knowledge import retrieval
    from sqp.models import Person

    c = admin_client
    near = [external(c, f"Data store number {n} is protected with AES.") for n in range(6)]
    mobile = external(c, "We do not offer a mobile application.")
    qn, _ = live_qn(c)
    fake = turn_on(monkeypatch)
    me = db.scalars(select(Person)).one()
    admin = Principal(person_id=me.id, display_name="a", roles=frozenset({Role.ADMIN}))
    question = "Is the mobile application scrambled with a cipher?"

    def offered(limit: int) -> list[str]:
        found = retrieval.for_questionnaire(
            db, admin, uuid.UUID(qn), query=question, limit=limit, ranker=semantic.Ranker(fake)
        )
        db.rollback()
        return [str(e.item_id) for e in found.eligible]

    by_meaning = {n["id"] for n in near}
    # Five places: four by meaning, and the fifth for the closest word match below that cut.
    five = offered(5)
    assert set(five[:4]) < by_meaning and five[4] == mobile["id"]
    # Fewer than five places leaves none to reserve, and a list that is not cut needs no rescue.
    assert mobile["id"] not in offered(4)
    assert offered(20)[-1] == mobile["id"] and len(offered(20)) == 7


# --------------------------------------------------------------------------------------- the vectors


def test_vectors_are_stored_once_and_rebuilt_only_when_stale(
    admin_client: Any, db: Session, monkeypatch: Any
) -> None:
    c = admin_client
    external(c, ENCRYPTED)
    external(c, BACKUPS)
    qn, _ = live_qn(c)
    fake = turn_on(monkeypatch)
    retrieve(c, qn, REWORDED)
    assert sorted(fake.statements) == sorted([ENCRYPTED, BACKUPS]) and rows(db) == 2
    retrieve(c, qn, "Another question about a cipher")
    assert len(fake.statements) == 2  # only the question was embedded the second time
    # A new process has nothing in memory: it reads the stored vectors and computes none.
    second = turn_on(monkeypatch)
    retrieve(c, qn, REWORDED)
    assert second.statements == []
    # A vector whose text no longer matches is not used.
    one = db.scalars(select(KnowledgeEmbedding.revision_id)).first()
    stale = update(KnowledgeEmbedding).where(KnowledgeEmbedding.revision_id == one)
    db.execute(stale.values(text_hash="0" * 64))
    db.commit()
    third = turn_on(monkeypatch)
    retrieve(c, qn, REWORDED)
    assert len(third.statements) == 1
    # Vectors from another model are never compared with this one's: all are rebuilt.
    other = turn_on(monkeypatch, FakeEmbedder("fake-v2"))
    retrieve(c, qn, REWORDED)
    assert len(other.statements) == 2 and rows(db) == 2
    assert set(db.scalars(select(KnowledgeEmbedding.model))) == {"fake-v2"}


def test_customer_names_never_reach_the_model(admin_client: Any, monkeypatch: Any) -> None:
    c = admin_client
    approve(
        c,
        mk(
            c,
            "For Northwind Traders we keep encrypted backups for ninety days.",
            applicability="customer_specific",
            customer_refs=["Northwind Traders"],
            disclosure="external",
        ),
    )
    qn, _ = live_qn(c, customer="Northwind Traders")
    fake = turn_on(monkeypatch)
    found = retrieve(c, qn, "How long does Northwind Traders get encrypted backups?")
    assert len(found["eligible"]) == 1
    texts = [t for _, t in fake.seen]
    assert len(texts) == 2 and all("northwind" not in t.lower() for t in texts)
    assert all(semantic.NEUTRAL_CUSTOMER in t for t in texts)


def test_the_index_command_builds_missing_vectors(admin_client: Any, db: Session, app: Any) -> None:
    c = admin_client
    external(c, ENCRYPTED)
    mk(c, "A draft is not indexed.", disclosure="external")
    fake = FakeEmbedder()
    assert semantic.index_all(app.state.sessionmaker, semantic.Ranker(fake)) == 1
    assert fake.statements == [ENCRYPTED] and rows(db) == 1


# ------------------------------------------------------------------------------------- configuration


def test_enabled_without_a_usable_model_refuses_to_start(database_url: str, tmp_path: Path) -> None:
    nowhere = str(tmp_path / "none")
    missing = make_settings(database_url, semantic_retrieval=True, embedding_model_path=nowhere)
    with pytest.raises(EmbeddingUnavailable, match="missing"):
        create_app(missing)
    for name in embedding.FILES:
        (tmp_path / name).write_bytes(b"not the pinned file")
    altered = make_settings(database_url, semantic_retrieval=True, embedding_model_path=str(tmp_path))
    with pytest.raises(EmbeddingUnavailable, match="pinned hash"):
        create_app(altered)


def test_the_index_command_does_nothing_when_off(database_url: str, monkeypatch: Any, capsys: Any) -> None:
    for k, v in {
        "SQP_ENVIRONMENT": "production",
        "SQP_DATABASE_URL": database_url,
        "SQP_SECRET_KEY": "s" * 40,
        "SQP_ENCRYPTION_KEY": "e" * 40,
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SQP_SEMANTIC_RETRIEVAL", raising=False)
    get_settings.cache_clear()
    try:
        assert cli_main(["embeddings"]) == 0
    finally:
        get_settings.cache_clear()
    assert "off" in capsys.readouterr().out


def test_the_fetch_script_pins_the_same_files_as_the_application() -> None:
    script = Path(__file__).resolve().parents[2] / "ops" / "fetch-embedding-model.py"
    spec = importlib.util.spec_from_file_location("fetch_embedding_model", script)
    assert spec is not None and spec.loader is not None
    fetch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fetch)
    assert (fetch.REPOSITORY, fetch.REVISION, fetch.FILES) == (
        embedding.REPOSITORY,
        embedding.REVISION,
        embedding.FILES,
    )
    assert embedding.REVISION[:8] in embedding.MODEL_ID


# ------------------------------------------------------------------------------------ the real model

MODEL_DIR = os.environ.get("SQP_TEST_EMBEDDING_MODEL")
real_model = pytest.mark.skipif(not MODEL_DIR, reason="SQP_TEST_EMBEDDING_MODEL is not set")


@real_model
def test_real_model_places_a_rewording_nearer_than_an_unrelated_statement() -> None:
    assert MODEL_DIR is not None
    model = OnnxEmbedder(MODEL_DIR)
    statements = model.embed([ENCRYPTED, BACKUPS, "Security awareness training is mandatory every year."])
    assert statements.shape == (3, embedding.DIMENSIONS) and statements.dtype == np.float32
    assert np.allclose(np.linalg.norm(statements, axis=1), 1.0, atol=1e-5)
    question = model.embed([REWORDED], query=True)[0]
    scores = statements @ question
    assert int(np.argmax(scores)) == 0 and scores[0] - max(scores[1], scores[2]) > 0.05
    # The same text gives the same vector, alone or in a batch with longer texts.
    alone = model.embed([ENCRYPTED])[0]
    assert np.allclose(alone, statements[0], atol=1e-4)
    assert model.embed([]).shape == (0, embedding.DIMENSIONS)


@real_model
def test_real_model_end_to_end_through_the_api(database_url: str, tmp_path: Path) -> None:
    from tests.conftest import Client, do_setup

    assert MODEL_DIR is not None
    on = make_settings(database_url, semantic_retrieval=True, embedding_model_path=MODEL_DIR)
    application = create_app(on)
    try:
        with Client(application) as c:
            do_setup(c)
            encrypted = external(c, ENCRYPTED)
            external(c, BACKUPS)
            qn, _ = live_qn(c)
            found = retrieve(c, qn, REWORDED)
            assert found["discovery"]["method"] == "semantic"
            assert found["eligible"][0]["item_id"] == encrypted["id"]
    finally:
        application.state.engine.dispose()
    # An altered model file is refused.
    copy = tmp_path / "model"
    shutil.copytree(MODEL_DIR, copy)
    with (copy / "tokenizer.json").open("ab") as fh:
        fh.write(b" ")
    with pytest.raises(EmbeddingUnavailable, match="pinned hash"):
        OnnxEmbedder(copy)
