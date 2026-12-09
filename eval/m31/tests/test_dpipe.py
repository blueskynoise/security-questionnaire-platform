"""Tests for the staged approach D pipeline (Amendment 4). Synthetic data only; no API, no embeddings."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import approaches as AP  # noqa: E402
import dpipe as D  # noqa: E402
import gold as GL  # noqa: E402
import llm  # noqa: E402
from sqp.normalization.cluster import candidate_pairs  # noqa: E402


@pytest.fixture(scope="module")
def gc():
    return GL.load("small-dev")


def lexical(base):
    """Stand-in for embedding discovery: lexical candidates only (deterministic, offline)."""
    nom = {(i, j) for i, j, _ in candidate_pairs([c.features.subject for c in base.clusters], 0.25)}
    return nom, {}


def fake_model(s1: str, s2: str) -> dict:
    """A deterministic stand-in for the model, producing every interpretation path."""
    w1, w2 = set(s1.lower().split()), set(s2.lower().split())
    sim = len(w1 & w2) / max(1, len(w1 | w2))
    h = int(D.input_hash(s1, s2)[:4], 16) % 10
    none = [{"dimension": "none", "s1_excerpt": "", "s2_excerpt": ""}]
    if h == 9:
        rel, diffs = "Equivalent", [{"dimension": "scope", "s1_excerpt": "not a substring xyz", "s2_excerpt": ""}]
    elif sim >= 0.2 or h < 3:
        rel, diffs = "Equivalent", none
    elif h == 3:
        rel, diffs = "Weaker", [{"dimension": "scope", "s1_excerpt": s1.split()[0], "s2_excerpt": s2.split()[0]}]
    elif h == 4:
        rel, diffs = "Contradictory", none
    else:
        rel, diffs = "Unrelated", none
    return {"relation": rel, "differences": diffs, "contradiction_needs_context": h == 4 and sim > 0.1,
            "rationale": "test"}


def answer(batch: Path, refuse: set[str] = frozenset()) -> str:
    doc = json.loads(batch.read_text())
    lines = []
    for x in doc["items"]:
        if x["request_id"] in refuse:
            lines.append({"request_id": x["request_id"], "status": "refusal", "stop_details": "test"})
        else:
            lines.append({"request_id": x["request_id"], "output": fake_model(x["S1"], x["S2"])})
    return "".join(json.dumps(x) + "\n" for x in lines)


def drive_oob(run: D.Run, tmp: Path, ctx=None, rounds: int = 20) -> dict:
    """export -> answer -> ingest -> group until complete (the out-of-band loop)."""
    for k in range(rounds):
        res = D.group(run, ctx)
        if res["status"] == "complete":
            return res
        for b in D.export(run, batch_size=7):
            f = tmp / f"pred-{k}-{b.parent.name}-{b.name}.jsonl"
            f.write_text(answer(b))
            D.ingest(run, f, "oob", executor="test")
    raise AssertionError("did not converge")


class DirectAdj:
    """The in-process adjudication approach D performs, with the fake model in place of the API."""

    def __init__(self, base, texts):
        self.fallback = AP.rule_adjudicator(base, 0.34, 0.25)
        self.base, self.texts, self.calls, self.phase = base, texts, 0, "nominated"

    def __call__(self, i, j):
        cl = self.base.clusters
        if AP._restricted(cl[i].features) or AP._restricted(cl[j].features):
            f = self.fallback(i, j)
            return AP.Edge(f.label, f.stronger, f.detail, "rule_fallback_restricted")
        s1, s2 = self.texts[i], self.texts[j]
        self.calls += 1
        return llm.interpret(i, j, {"out": fake_model(s1, s2), "stop": "end_turn"}, s1, s2)


def test_oob_pipeline_matches_in_process_grouping(gc, tmp_path):
    run = D.init_run(tmp_path / "run", "small-dev", "oob", "exploratory", discover_fn=lexical, gc=gc)
    ctx = D.context(run, gc)
    res = drive_oob(run, tmp_path, ctx)
    assert res["usage"]["requests_by_phase"].get("anchor", 0) > 0, "fixture should exercise anchor rounds"
    direct = DirectAdj(ctx.base, ctx.texts)
    group_of, edges, ambiguous = AP.consolidate(ctx.base, ctx.nominated, direct, 6)
    g = json.loads((run.path / "groups.json").read_text())
    assert g["group_of"] == group_of
    assert g["ambiguous"] == ambiguous
    assert [[a, b, e.label, e.stronger, e.source] for (a, b), e in sorted(edges.items())] == [x[:5] for x in g["edges"]]
    assert res["usage"]["invalid_model_output"] > 0  # the excerpt check ran on out-of-band answers too
    r = D.score_run(run, ctx)
    assert r["execution_mode"] == "oob" and r["approach"] == "D_semantic_llm[oob]"


def test_restricted_statements_never_requested_or_exported(gc, tmp_path):
    run = D.init_run(tmp_path / "run", "small-dev", "oob", "exploratory", discover_fn=lexical, gc=gc)
    ctx = D.context(run, gc)
    drive_oob(run, tmp_path, ctx)
    restricted = [t for t, r in zip(ctx.texts, ctx.restricted, strict=True) if r]
    assert restricted and any(ctx.restricted[i] or ctx.restricted[j] for i, j in ctx.nominated)
    for r in run.requests():
        assert not (ctx.restricted[r["pair"][0]] or ctx.restricted[r["pair"][1]])
    exported = "".join(p.read_text() for p in (run.path / "export").rglob("*.json"))
    assert not any(t in exported for t in restricted)
    g = json.loads((run.path / "groups.json").read_text())
    assert g["usage"]["pair_counts"]["restricted_pairs_not_sent"] > 0


def test_export_contains_only_what_adjudication_needs(gc, tmp_path):
    run = D.init_run(tmp_path / "run", "small-dev", "oob", "exploratory", discover_fn=lexical, gc=gc)
    doc = json.loads(D.export(run)[0].read_text())
    assert set(doc) == {"format", "prompt_version", "instructions", "items"}
    assert all(set(x) == {"request_id", "S1", "S2"} for x in doc["items"])
    assert llm.SYSTEM in doc["instructions"]
    for word in ("gold", "assertion", "expected", "approach C", "score"):
        assert word not in json.dumps(doc).replace(llm.SYSTEM, "")


def test_request_ids_are_stable_and_mode_independent(gc, tmp_path):
    a = D.init_run(tmp_path / "a", "small-dev", "oob", "exploratory", discover_fn=lexical, gc=gc)
    b = D.init_run(tmp_path / "b", "small-dev", "api", "exploratory", discover_fn=lexical, gc=gc)
    ka = [(r["request_id"], r["input_hash"]) for r in a.requests()]
    assert ka == [(r["request_id"], r["input_hash"]) for r in b.requests()]
    r = a.requests()[0]
    assert r["input_hash"] == D.input_hash(r["s1"], r["s2"]) and r["request_id"] == "r-" + r["input_hash"][:16]


def test_validation_reports_and_excludes_bad_records(gc, tmp_path):
    run = D.init_run(tmp_path / "run", "small-dev", "oob", "exploratory", discover_fn=lexical, gc=gc)
    reqs = run.requests()
    good = lambda r: {"request_id": r["request_id"], "output": fake_model(r["s1"], r["s2"])}  # noqa: E731
    bad_enum = dict(good(reqs[1]), output=dict(fake_model(reqs[1]["s1"], reqs[1]["s2"]), relation="Same"))
    extra = dict(good(reqs[2]), output=dict(fake_model(reqs[2]["s1"], reqs[2]["s2"]), confidence=0.9))
    wrong_hash = dict(good(reqs[3]), input_hash="0" * 64)
    conflict_a = good(reqs[4])
    conflict_b = dict(good(reqs[4]), output=dict(fake_model(reqs[4]["s1"], reqs[4]["s2"]), rationale="other"))
    lines = [good(reqs[0]), bad_enum, extra, wrong_hash, conflict_a, conflict_b, good(reqs[0]),
             {"request_id": "r-unknown", "output": {}}]
    f = tmp_path / "p.jsonl"
    f.write_text("".join(json.dumps(x) + "\n" for x in lines) + "{not json\n")
    entry = D.ingest(run, f, "oob", executor="test")
    v = entry["validation"]
    assert v["invalid_record"] == 4 and v["invalid_json"] == 1 and v["duplicate_request_ids"] == 2
    preds, stats = D.load_predictions(run)
    assert set(preds) == {reqs[0]["input_hash"]}  # conflicting duplicates are not applied
    assert stats["conflicting_duplicate_in_file"] == 1 and stats["duplicate_in_file"] == 1
    st = D.group(run)
    assert st["status"] == "awaiting_predictions" and st["outstanding"] == len(reqs) - 1


def test_first_answer_wins_and_raw_files_are_immutable(gc, tmp_path):
    run = D.init_run(tmp_path / "run", "small-dev", "oob", "exploratory", discover_fn=lexical, gc=gc)
    r = run.requests()[0]
    f1, f2 = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    f1.write_text(json.dumps({"request_id": r["request_id"], "status": "refusal", "stop_details": "x"}) + "\n")
    f2.write_text(json.dumps({"request_id": r["request_id"], "output": fake_model(r["s1"], r["s2"])}) + "\n")
    D.ingest(run, f1, "oob", executor="t")
    with pytest.raises(SystemExit):
        D.ingest(run, f1, "oob", executor="t")  # same bytes twice
    D.ingest(run, f2, "oob", executor="t")
    preds, stats = D.load_predictions(run)
    assert preds[r["input_hash"]]["status"] == "refusal" and stats["already_answered"] == 1
    raw = run.path / "raw" / run.manifest()[0]["file"]
    raw.write_text(raw.read_text() + "\n")
    with pytest.raises(SystemExit, match="modified"):
        D.load_predictions(run)
    with pytest.raises(FileExistsError):
        D.write_once(raw, b"x")
    with pytest.raises(SystemExit, match="never overwritten"):
        D.init_run(run.path, "small-dev", "oob", "exploratory", discover_fn=lexical, gc=gc)


def test_refusals_and_errors_are_indeterminate(gc, tmp_path):
    e = llm.interpret(0, 1, D.to_record({"request_id": "x", "status": "refusal", "stop_details": "c"}), "a", "b")
    assert (e.label, e.source) == ("Indeterminate", "refusal")
    e = llm.interpret(0, 1, D.to_record({"request_id": "x", "status": "error", "error": "boom"}), "a", "b")
    assert (e.label, e.source) == ("Indeterminate", "error")


def test_sample_mode_adjudicates_only_the_sample_and_still_asks_anchors(gc, tmp_path):
    run = D.init_run(tmp_path / "run", "small-dev", "oob", "exploratory", sample=40, seed=3, discover_fn=lexical, gc=gc)
    ctx = D.context(run, gc)
    assert len([r for r in run.requests() if r["phase"] == "nominated"]) == 40
    res = drive_oob(run, tmp_path, ctx)
    assert res["usage"]["pair_counts"]["not_sampled"] > 0
    assert D.score_run(run, ctx)["approach"] == "D_semantic_llm[oob][sample]"


def test_call_cap_marks_excess_requests_capped(gc, tmp_path):
    run = D.init_run(tmp_path / "run", "small-dev", "oob", "exploratory", max_calls=10, discover_fn=lexical, gc=gc)
    reqs = run.requests()
    assert sum(r["status"] == "requested" for r in reqs) == 10 and any(r["status"] == "capped" for r in reqs)
    res = drive_oob(run, tmp_path, D.context(run, gc))
    assert res["usage"]["pair_counts"]["capped"] > 0


def test_sealed_corpus_is_refused_without_approval(tmp_path):
    with pytest.raises(SystemExit, match="sealed"):
        D.init_run(tmp_path / "h", "holdout2", "oob", "formal")
    assert not (tmp_path / "h").exists()


class FakeClient:
    """Messages API stand-in returning the fake model's answer with usage."""

    def __init__(self, refuse_first: bool = False):
        self.calls, self.refuse_first = 0, refuse_first
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.calls += 1
        assert kw["model"] == llm.MODEL and kw["system"] == llm.SYSTEM and kw["thinking"] == {"type": "adaptive"}
        text = kw["messages"][0]["content"]
        s1, s2 = text[4:text.index("</S1>")], text[text.index("<S2>") + 4:-5]
        usage = SimpleNamespace(input_tokens=1360, output_tokens=800)
        if self.refuse_first and self.calls == 1:
            return SimpleNamespace(stop_reason="refusal", stop_details="t", content=[], usage=usage, model=llm.MODEL)
        block = SimpleNamespace(type="text", text=json.dumps(fake_model(s1, s2)))
        return SimpleNamespace(stop_reason="end_turn", content=[block], usage=usage, model=llm.MODEL)


def test_api_mode_shares_schema_grouping_and_enforces_spend(gc, tmp_path):
    run = D.init_run(tmp_path / "api", "small-dev", "api", "exploratory", discover_fn=lexical, gc=gc)
    client = FakeClient(refuse_first=True)
    out = D.run_api(run, max_usd=0.05, client=client)  # 0.05 / 0.02144 per call -> stops after 3 calls
    assert out["calls"] == 3 and out["skipped_for_spend"] > 0
    out = D.run_api(run, max_usd=0.05, client=client)
    assert out["calls"] == 0, "spend recorded in earlier raw files counts against the run"
    for _ in range(20):
        if D.group(run)["status"] == "complete":
            break
        D.run_api(run, max_usd=100, client=client)
    g = json.loads((run.path / "groups.json").read_text())
    assert g["usage"]["models_reported"] == {llm.MODEL: g["usage"]["answered_requests"] - g["usage"]["answered_but_unused"]}
    oob = D.init_run(tmp_path / "oob", "small-dev", "oob", "exploratory", discover_fn=lexical, gc=gc)
    drive_oob(oob, tmp_path)
    g2 = json.loads((oob.path / "groups.json").read_text())
    # One refusal aside, both modes give the same grouping for the same answers.
    diff = [(a, b) for a, b in zip(g["edges"], g2["edges"], strict=False) if a[:5] != b[:5]]
    assert len(diff) <= 1 and (not diff or diff[0][0][4] == "refusal")


def test_api_mode_without_key_fails_loudly(gc, tmp_path, monkeypatch):
    monkeypatch.delenv("M31_TEST_ABSENT_KEY", raising=False)
    run = D.init_run(tmp_path / "api", "small-dev", "api", "exploratory", discover_fn=lexical, gc=gc)
    with pytest.raises(SystemExit, match="not evaluated"):
        D.run_api(run, max_usd=1, api_key_env="M31_TEST_ABSENT_KEY")



def test_neighbourhood_sample_takes_whole_neighbourhoods(gc, tmp_path):
    run = D.init_run(tmp_path / "run", "small-dev", "oob", "exploratory", sample=15, seed=2,
                     discover_fn=lexical, gc=gc, sample_mode="neighbourhood")
    ctx = D.context(run, gc)
    assert len(ctx.sample) >= 15 and run.meta["sample"]["mode"] == "neighbourhood"
    nodes = {i for p in ctx.sample for i in p}
    eligible = {p for p in ctx.nominated if not (ctx.restricted[p[0]] or ctx.restricted[p[1]])}
    seeds = [s for s in nodes if all((min(s, x), max(s, x)) in ctx.sample
                                     for x in nodes if (min(s, x), max(s, x)) in eligible)]
    assert seeds, "at least one cluster has all its nominated pairs inside the sample"
    drive_oob(run, tmp_path, ctx)
