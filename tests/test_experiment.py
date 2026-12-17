"""E4 tests: runner, export and review CSVs, with a stub LLM and synthetic data."""

from __future__ import annotations

import csv
import json

import pytest
from evals import e4, export_claims, make_review_e4, run_experiment

from matchday.agent import graph, llm
from tests.test_revise_loop import (
    BAD_NUMBER,
    GOOD_1,
    GOOD_2,
    NO_CITE,
    ScriptedLLM,
    drop,
    fix,
    revisions,
)
from tests.test_step5 import _make_store, _stub_search

CLEAN = {"created_at": "2026-12-17T00:00:00+00:00", "git_sha": "abc1234", "dirty": False}
FIXED_TEXT = "Alpha FC has won 3 matches."


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """One-fixture experiment: the loop fixes b1, drops b2. Returns (runs_dir, seeds used)."""
    seeds = []

    def make_llm(role, seed):
        seeds.append(seed)
        return ScriptedLLM(
            [GOOD_1, BAD_NUMBER, GOOD_2, NO_CITE],
            revisions(fix("b1", FIXED_TEXT, "F1"), drop("b2")),
        )

    monkeypatch.setattr(llm, "get_chat_model", make_llm)
    monkeypatch.setattr(e4, "load_fixture_ids", lambda: ["fx_test"])
    for module in (graph, run_experiment):
        monkeypatch.setattr(module, "run_provenance", lambda: dict(CLEAN))
    (tmp_path / "results").mkdir()
    return tmp_path, seeds


def _run(runs_dir, *tags):
    for tag in tags or e4.CONDITIONS:
        run_experiment.run_chunk(tag, _make_store(), runs_dir, search_fn=_stub_search)


def _read_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_fixture_set():
    data = json.loads(e4.FIXTURES_FILE.read_text())["experiment"]
    ids = {fx["game_id"] for fx in data}
    used = set()
    for name in ("fixtures.json", "fixtures_heldout.json"):
        for fixtures in json.loads((e4.REPO / "evals" / name).read_text()).values():
            used |= {fx["game_id"] for fx in fixtures}
    assert len(ids) == len(data) == 20
    assert not ids & used
    assert all(fx["season_name"] == "2026" and not fx["knockout_game"] for fx in data)


def test_conditions():
    assert len(e4.CONDITIONS) == 8
    assert e4.CONDITIONS["e4_small_loopoff_s42"] == ("small", False, 42)
    assert e4.CONDITIONS["e4_large_loopon_s43"] == ("large", True, 43)


def test_runner_logs_each_condition_and_skips_finished_runs(lab):
    runs_dir, seeds = lab
    _run(runs_dir, "e4_small_loopon_s43")
    _run(runs_dir, "e4_small_loopon_s43")

    assert seeds == [43]
    (run,) = run_experiment.load_runs(runs_dir)
    assert (run["model"], run["loop"], run["seed"]) == ("small", True, 43)
    assert run["model_tag"] == llm.model_tag("small")
    assert run["review"]["outcome"] == "skipped"
    assert list((runs_dir / "results").iterdir()) == []


@pytest.mark.parametrize(
    ("change", "message"),
    [({"dirty": True}, "uncommitted changes"), ({"git_sha": "other99"}, "earlier E4 runs used")],
)
def test_runner_refuses_dirty_or_changed_code(lab, monkeypatch, change, message):
    runs_dir, _ = lab
    _run(runs_dir, "e4_small_loopoff_s42")
    monkeypatch.setattr(run_experiment, "run_provenance", lambda: CLEAN | change)
    with pytest.raises(SystemExit, match=message):
        _run(runs_dir, "e4_small_loopon_s42")
    assert len(run_experiment.load_runs(runs_dir)) == 1


def test_find_problems(lab):
    runs_dir, _ = lab
    _run(runs_dir)
    runs = run_experiment.load_runs(runs_dir)
    assert e4.find_problems(runs, ["fx_test"]) == []

    for change, message in [
        ({"dirty": True}, "uncommitted"),
        ({"git_sha": "other99"}, "git_sha"),
        ({"num_ctx": 4096}, "num_ctx"),
        ({"model_tag": "other:4b"}, "different models"),
        ({"seed": 7}, "do not match their tag"),
        ({"fixture_id": "fx_other"}, "outside the experiment set"),
    ]:
        assert message in " ".join(
            e4.find_problems([{**runs[0], **change}, *runs[1:]], ["fx_test"])
        )
    assert "ran twice" in " ".join(e4.find_problems([*runs, runs[0]], ["fx_test"]))


def test_export_needs_every_run(lab):
    runs_dir, _ = lab
    results = runs_dir / "results"
    _run(runs_dir, "e4_small_loopoff_s42")
    with pytest.raises(SystemExit, match="1 E4 runs logged, 7 missing"):
        export_claims.export_e4(run_experiment.load_runs(runs_dir), results)
    assert list(results.iterdir()) == []


def test_export_and_review_csvs(lab):
    runs_dir, _ = lab
    results = runs_dir / "results"
    _run(runs_dir)
    export_claims.export_e4(run_experiment.load_runs(runs_dir), results)
    rows = [json.loads(line) for line in (results / e4.EXPORT_NAME).read_text().splitlines()]
    assert [r["experiment"] for r in rows] == list(e4.CONDITIONS)
    loop_on = rows[1]
    assert loop_on["round_counts"][0]["failed"] == 1 and loop_on["duplicates_removed"] == [0, 0]
    assert {t["node"] for t in loop_on["token_counts"]} == {"plan", "draft", "revise"}
    assert loop_on["revisions"][0]["before"]["cited_facts"][0]["text"]

    make_review_e4.write_reviews(results)
    fixed = _read_csv(results / "review_e4_fixed.csv")
    assert [(r["condition"], r["repeat"]) for r in fixed] == [
        ("small_loopon", "42"),
        ("large_loopon", "42"),
        ("large_loopon", "43"),
        ("small_loopon", "43"),
    ]
    assert {(r["original_text"], r["revised_text"]) for r in fixed} == {
        (BAD_NUMBER.text, FIXED_TEXT)
    }
    assert {(r["status_before"], r["status_after"]) for r in fixed} == {("FAILED", "VERIFIED")}
    assert {r["label_group"] for r in fixed} == {"1"}

    flagged = _read_csv(results / "review_e4_flagged.csv")
    assert len(flagged) == 8  # two rejected claims in each of the four loop-off runs
    assert {r["condition"] for r in flagged} == {"small_loopoff", "large_loopoff"}
    assert {r["revised_text"] for r in flagged} == {""}

    sample = _read_csv(results / "review_e4_sample.csv")
    assert len(sample) == 4 + 6 + 4 + 6  # fewer than 10 verified claims exist per condition
    assert {r["human_label"] for r in fixed + flagged + sample} == {""}

    with pytest.raises(SystemExit, match="not overwriting"):
        make_review_e4.write_reviews(results)


def test_claim_outcomes():
    def rev(claim_id, action, status_after, duplicate_of=None, text="new"):
        return {
            "claim_id": claim_id,
            "action": action,
            "before": {"text": "old"},
            "after": None if action == "drop" else {"text": text},
            "status_before": "FAILED",
            "reason_before": "",
            "status_after": status_after,
            "duplicate_of": duplicate_of,
        }

    run = {
        "revisions": [
            rev("a", "fix", "FAILED", text="first try"),
            rev("b", "drop", None),
            rev("c", "fix", None, duplicate_of="z"),
            rev("d", "no_response", "FAILED"),
            rev("x", "ignored", None),
            rev("a", "fix", "VERIFIED", text="second try"),
        ]
    }
    outcomes = {o["claim_id"]: o for o in e4.claim_outcomes(run)}
    assert {k: o["outcome"] for k, o in outcomes.items()} == {
        "a": "fixed",
        "b": "dropped",
        "c": "duplicate",
        "d": "still_failing",
    }
    assert outcomes["a"]["after"] == {"text": "second try"} and outcomes["a"]["rounds"] == 2
