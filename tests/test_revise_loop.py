"""Verify-revise loop tests: the full graph with a scripted stub LLM. No Ollama."""

from __future__ import annotations

import asyncio
import json

import pytest

from matchday.agent.graph import build_graph
from matchday.agent.nodes import _unique_claim_ids
from matchday.agent.state import (
    AnglePlan,
    Claim,
    NotesDraft,
    PlanOutput,
    RevisedClaim,
    RevisionOutput,
)
from matchday.config import Settings
from tests.test_step5 import FAKE_FACT_1, FAKE_FACT_2, _make_store, _stub_search

PLAN = PlanOutput(angles=[AnglePlan(fact_type="TEAM_FORM", query="recent form")])
GOOD_1 = Claim(claim_id="g1", section="headline", text="Alpha FC has 3 wins.", fact_ids=["F1"])
GOOD_2 = Claim(
    claim_id="g2", section="head_to_head", text="Alpha FC leads Beta United.", fact_ids=["F2"]
)
BAD_NUMBER = Claim(claim_id="b1", section="form", text="Alpha FC has 9 wins.", fact_ids=["F1"])
NO_CITE = Claim(claim_id="b2", section="context", text="Alpha FC is in form.", fact_ids=[])
PARSE_ERROR = ValueError("bad json")


def fix(claim_id: str, text: str, *labels: str) -> RevisedClaim:
    return RevisedClaim(claim_id=claim_id, action="fix", text=text, fact_ids=list(labels))


def drop(claim_id: str) -> RevisedClaim:
    return RevisedClaim(claim_id=claim_id, action="drop", text="", fact_ids=[])


def revisions(*items: RevisedClaim) -> RevisionOutput:
    return RevisionOutput(revisions=list(items))


class _Message:
    usage_metadata = {"input_tokens": 10, "output_tokens": 20}


class ScriptedLLM:
    """Returns the scripted outputs per schema in order. An exception is a parse error."""

    def __init__(self, claims: list[Claim], *revise_outputs, draft_outputs=None):
        self._scripts = {
            PlanOutput: [PLAN],
            NotesDraft: draft_outputs or [NotesDraft(fixture_id="fx_test", claims=claims)],
            RevisionOutput: list(revise_outputs),
        }
        self.system_prompts: dict[type, str] = {}
        self.prompts: dict[type, list[str]] = {schema: [] for schema in self._scripts}

    def with_structured_output(self, schema, **kwargs):
        llm = self

        class Chain:
            async def ainvoke(self, messages):
                llm.system_prompts[schema] = messages[0].content
                llm.prompts[schema].append(messages[1].content)
                out = llm._scripts[schema].pop(0)
                failed = isinstance(out, Exception)
                return {
                    "raw": _Message(),
                    "parsed": None if failed else out,
                    "parsing_error": out if failed else None,
                }

        return Chain()


@pytest.fixture
def run(tmp_path):
    """Run the graph. Returns (final state, run record)."""

    def _run(llm: ScriptedLLM, loop: bool = True, max_rounds: int = 2):
        state = {
            "fixture_id": "fx_test",
            "model_role": "small",
            "loop": loop,
            "max_revise_rounds": max_rounds,
            "run_id": "test-run",
        }
        configurable = {
            "store": _make_store(),
            "llm": llm,
            "search_fn": _stub_search,
            "team_names": {"tA": "Alpha FC", "tB": "Beta United"},
            "runs_dir": tmp_path,
        }
        result = asyncio.run(build_graph().ainvoke(state, config={"configurable": configurable}))
        record = json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[-1])
        return result, record

    return _run


def _statuses(record) -> dict[str, str]:
    return {r["claim_id"]: r["status"] for r in record["verification"]}


def _claims(record) -> dict[str, dict]:
    return {c["claim_id"]: c for c in record["claims"]}


def test_fixed_in_round_1(run):
    llm = ScriptedLLM(
        [GOOD_1, BAD_NUMBER], revisions(fix("b1", "Alpha FC has won 3 matches.", "F1"))
    )
    _, record = run(llm)

    assert record["rounds_used"] == 1
    assert record["max_revise_rounds"] == 2
    assert record["round_counts"] == [
        {"round": 0, "verified": 1, "failed": 1, "unsupported": 0},
        {"round": 1, "verified": 2, "failed": 0, "unsupported": 0},
    ]
    assert _claims(record)["b1"] == {
        "claim_id": "b1",
        "section": "form",
        "text": "Alpha FC has won 3 matches.",
        "fact_ids": [FAKE_FACT_1["fact_id"]],
    }
    (action,) = record["revisions"]
    assert action["reason_before"].startswith("numbers not in cited facts")
    del action["reason_before"]
    assert action.pop("duplicate_of") is None
    assert action == {
        "round": 1,
        "claim_id": "b1",
        "action": "fix",
        "before": {"text": "Alpha FC has 9 wins.", "fact_ids": [FAKE_FACT_1["fact_id"]]},
        "after": {"text": "Alpha FC has won 3 matches.", "fact_ids": [FAKE_FACT_1["fact_id"]]},
        "status_before": "FAILED",
        "status_after": "VERIFIED",
    }


def test_dropped_claim_is_removed_and_recorded(run):
    llm = ScriptedLLM([GOOD_1, NO_CITE], revisions(drop("b2")))
    _, record = run(llm)

    assert list(_claims(record)) == ["g1"]
    assert record["rounds_used"] == 1
    (action,) = record["revisions"]
    assert action["action"] == "drop"
    assert action["before"]["text"] == NO_CITE.text
    assert action["after"] is None
    assert (action["status_before"], action["status_after"]) == ("UNSUPPORTED", None)


def test_still_failing_after_max_rounds_stays_in_draft(run):
    llm = ScriptedLLM(
        [GOOD_1, BAD_NUMBER],
        revisions(fix("b1", "Alpha FC has 8 wins.", "F1")),
        revisions(fix("b1", "Alpha FC has 7 wins.", "F1")),
    )
    result, record = run(llm)

    assert record["rounds_used"] == 2
    assert len(llm.prompts[RevisionOutput]) == 2
    assert _claims(record)["b1"]["text"] == "Alpha FC has 7 wins."
    assert _statuses(record)["b1"] == "FAILED"
    assert [a["status_after"] for a in record["revisions"]] == ["FAILED", "FAILED"]
    assert "Alpha FC has 7 wins." in result["final_notes"]
    assert "[FAILED" in result["final_notes"]


def test_loop_off_skips_revise(run):
    llm = ScriptedLLM([GOOD_1, BAD_NUMBER])
    _, record = run(llm, loop=False)

    assert llm.prompts[RevisionOutput] == []
    assert record["rounds_used"] == 0
    assert record["revisions"] == []
    assert len(record["round_counts"]) == 1
    assert _statuses(record)["b1"] == "FAILED"


def test_all_verified_or_zero_rounds_skips_revise(run):
    assert run(ScriptedLLM([GOOD_1, GOOD_2]))[1]["rounds_used"] == 0
    assert run(ScriptedLLM([GOOD_1, BAD_NUMBER]), max_rounds=0)[1]["rounds_used"] == 0


def test_verified_claims_are_byte_identical_after_loop(run):
    """Verified claims survive two rounds unchanged, even if the model tries to edit one."""
    draft = [GOOD_1, BAD_NUMBER, GOOD_2, NO_CITE]
    _, baseline = run(ScriptedLLM(draft), loop=False)
    llm = ScriptedLLM(
        draft,
        revisions(
            fix("g1", "Alpha FC has 2 wins.", "F2"),
            drop("g2"),
            fix("b1", "Alpha FC has 8 wins.", "F1"),
            fix("b2", "Alpha FC is in good form.", "F1"),
        ),
        revisions(fix("b2", "Changed after verification.", "F1"), drop("b1")),
    )
    _, record = run(llm)

    before, after = _claims(baseline), _claims(record)
    for cid in ("g1", "g2"):
        assert json.dumps(after[cid]).encode() == json.dumps(before[cid]).encode()
    # b2 was verified in round 1, so it is frozen in round 2
    assert after["b2"]["text"] == "Alpha FC is in good form."
    assert list(after) == ["g1", "g2", "b2"]
    ignored = [(a["round"], a["claim_id"]) for a in record["revisions"] if a["action"] == "ignored"]
    assert ignored == [(1, "g1"), (1, "g2"), (2, "b2")]


def test_prompt_has_only_rejected_claims_and_the_draft_facts(run):
    llm = ScriptedLLM([GOOD_1, BAD_NUMBER, GOOD_2, NO_CITE], revisions(drop("b1"), drop("b2")))
    run(llm)

    (prompt,) = llm.prompts[RevisionOutput]
    facts, rejected = prompt.split("Rejected claims:")
    assert BAD_NUMBER.text in rejected and NO_CITE.text in rejected
    assert "numbers not in cited facts" in rejected and "no fact citations" in rejected
    assert GOOD_1.text not in prompt and GOOD_2.text not in prompt
    # Facts are cited by label, and the facts block is the one the draft saw
    assert "fact_ids: F1" in rejected
    assert FAKE_FACT_1["fact_id"] not in prompt
    facts_block = facts.split("Facts retrieved:\n")[1].strip()
    assert facts_block.startswith("F0 [") and FAKE_FACT_2["text"] in facts_block
    assert facts_block in llm.prompts[NotesDraft][0]


def test_parse_failure_keeps_original_and_stops(run):
    """Two parse errors: the claim is kept, the failure is logged, no second round."""
    llm = ScriptedLLM([GOOD_1, BAD_NUMBER], PARSE_ERROR, PARSE_ERROR)
    _, record = run(llm)

    assert _claims(record)["b1"]["text"] == BAD_NUMBER.text
    assert _statuses(record)["b1"] == "FAILED"
    assert record["parse_failures"] == 1
    assert record["rounds_used"] == 1
    (action,) = record["revisions"]
    assert action["action"] == "parse_failure"
    assert action["before"] == action["after"]
    assert action["status_after"] == "FAILED"


def test_parse_retry_succeeds_and_both_calls_count_tokens(run):
    good = revisions(fix("b1", "Alpha FC has won 3 matches.", "F1"))
    _, record = run(ScriptedLLM([GOOD_1, BAD_NUMBER], PARSE_ERROR, good))

    assert record["parse_failures"] == 0
    assert _statuses(record)["b1"] == "VERIFIED"
    tokens = [t for t in record["token_counts"] if t["node"] == "revise"]
    assert tokens == [
        {"node": "revise", "input_tokens": 10, "output_tokens": 20, "round": 1},
        {"node": "revise", "input_tokens": 10, "output_tokens": 20, "round": 1},
    ]


def test_draft_parse_failure_reaches_run_record(run):
    llm = ScriptedLLM([], draft_outputs=[PARSE_ERROR, PARSE_ERROR])
    _, record = run(llm)

    assert record["parse_failures"] == 1
    assert [t["node"] for t in record["token_counts"]] == ["plan", "draft", "draft"]


def test_round_that_changes_nothing_stops_the_loop(run):
    llm = ScriptedLLM([GOOD_1, BAD_NUMBER], revisions(fix("b1", BAD_NUMBER.text, "F1")))
    _, record = run(llm)

    assert record["rounds_used"] == 1
    assert _statuses(record)["b1"] == "FAILED"


def test_skipped_and_unknown_ids(run):
    """A claim the model skips is kept, not dropped. An unknown id is not applied."""
    llm = ScriptedLLM([GOOD_1, NO_CITE], revisions(drop("zz")))
    _, record = run(llm)

    assert list(_claims(record)) == ["g1", "b2"]
    assert [(a["claim_id"], a["action"]) for a in record["revisions"]] == [
        ("zz", "ignored"),
        ("b2", "no_response"),
    ]


def test_repeated_ids_revise_only_the_rejected_claim(run):
    same_id = BAD_NUMBER.model_copy(update={"claim_id": "g1"})
    llm = ScriptedLLM([GOOD_1, same_id], revisions(drop("g1-2")))
    _, record = run(llm)

    assert [c["text"] for c in record["claims"]] == [GOOD_1.text]


def _copy(claim: Claim, claim_id: str, **update) -> Claim:
    return claim.model_copy(update={"claim_id": claim_id, **update})


@pytest.mark.parametrize("loop", [True, False])
def test_draft_duplicates_are_removed_and_counted(run, loop):
    """First occurrence and its id are kept. Case, spacing and the last period are ignored."""
    same = _copy(GOOD_1, "g9", text="alpha FC  has 3 wins", section="context", fact_ids=["F2"])
    repeated_id = _copy(GOOD_2, "g1")
    _, record = run(ScriptedLLM([GOOD_1, GOOD_2, same, repeated_id]), loop=loop)

    assert [(c["claim_id"], c["text"]) for c in record["claims"]] == [
        ("g1", GOOD_1.text),
        ("g2", GOOD_2.text),
    ]
    assert record["duplicates_removed"] == [2]
    assert record["round_counts"] == [{"round": 0, "verified": 2, "failed": 0, "unsupported": 0}]


def test_verified_claim_beats_an_earlier_reworded_copy(run):
    """The copy comes first and cites nothing. It is a duplicate, not a drop."""
    llm = ScriptedLLM([NO_CITE, GOOD_1], revisions(fix("b2", GOOD_1.text)))
    _, record = run(llm)

    assert list(_claims(record)) == ["g1"]
    assert _claims(record)["g1"]["fact_ids"] == [FAKE_FACT_1["fact_id"]]
    assert _statuses(record) == {"g1": "VERIFIED"}
    assert record["duplicates_removed"] == [0, 1]
    (action,) = record["revisions"]
    assert (action["action"], action["duplicate_of"]) == ("fix", "g1")
    assert action["status_after"] is None


def test_two_claims_reworded_to_the_same_text_keep_the_first(run):
    same = "Alpha FC has 3 wins."
    llm = ScriptedLLM(
        [BAD_NUMBER, NO_CITE], revisions(fix("b2", same, "F1"), fix("b1", same, "F1"))
    )
    _, record = run(llm)

    assert list(_claims(record)) == ["b1"]
    assert record["duplicates_removed"] == [0, 1]
    assert {a["claim_id"]: a["duplicate_of"] for a in record["revisions"]} == {
        "b1": None,
        "b2": "b1",
    }


def test_revise_prompt_forbids_rewording_unsupported_qualifiers(run):
    llm = ScriptedLLM([BAD_NUMBER], revisions(drop("b1")))
    run(llm)
    assert (
        "If a qualifier (season, window, location, comparison) is not supported by the cited "
        "facts, delete it; do not reword it into a different unsupported qualifier. "
        "Never add information that is not in the cited facts."
    ) in llm.system_prompts[RevisionOutput]


def test_unique_claim_ids():
    def ids(*values: str) -> list[str]:
        return [c["claim_id"] for c in _unique_claim_ids([{"claim_id": v} for v in values])]

    assert ids("C1", "C2") == ["C1", "C2"]
    assert ids("C1", "C1", "C1-2", "C1") == ["C1", "C1-3", "C1-2", "C1-4"]
    assert ids("", "C1", "") == ["C1-2", "C1", "C3"]


def test_fix_requires_text():
    with pytest.raises(ValueError, match="requires non-empty text"):
        fix("b1", "  ", "F1")


def test_loop_config_defaults():
    assert Settings.model_fields["loop_enabled"].default is False
    assert Settings.model_fields["max_revise_rounds"].default == 2


@pytest.mark.parametrize(
    ("flags", "configured", "expected"),
    [([], False, False), ([], True, True), (["--loop"], False, True), (["--no-loop"], True, False)],
)
def test_cli_flag_overrides_config(monkeypatch, flags, configured, expected):
    from typer.testing import CliRunner

    from matchday import cli
    from matchday.agent import graph

    seen = {}

    async def fake_run_notes(**kwargs):
        seen.update(kwargs)
        return {"error": "stop here"}

    monkeypatch.setattr(graph, "run_notes", fake_run_notes)
    monkeypatch.setattr(cli.DataStore, "from_parquet", lambda path: None)
    monkeypatch.setattr(cli.settings, "loop_enabled", configured)
    CliRunner().invoke(cli.app, ["notes", "fx_test", *flags])
    assert seen["loop"] is expected
