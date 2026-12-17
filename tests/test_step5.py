"""Step 5 tests: agent graph with stub LLM and stub search_fn.

No Ollama is required. The stub LLM returns fixed PlanOutput and NotesDraft.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import polars as pl
import pytest

from matchday.data.store import DataStore
from matchday.tracking.runlog import RunRecord

UTC = timezone.utc

# ---------------------------------------------------------------------------
# Synthetic store helpers (copied from test_step4.py)
# ---------------------------------------------------------------------------

T = [datetime(2026, m, 1, 20, 0, tzinfo=UTC) for m in range(1, 13)]


def _games(*rows) -> pl.DataFrame:
    cols: dict = {
        "game_id": [],
        "date_time_utc": [],
        "home_team_id": [],
        "away_team_id": [],
        "home_score": [],
        "away_score": [],
        "season_name": [],
        "knockout_game": [],
        "status": [],
    }
    for gid, date, hid, aid, hs, as_, sn, ko in rows:
        cols["game_id"].append(gid)
        cols["date_time_utc"].append(date)
        cols["home_team_id"].append(hid)
        cols["away_team_id"].append(aid)
        cols["home_score"].append(hs)
        cols["away_score"].append(as_)
        cols["season_name"].append(sn)
        cols["knockout_game"].append(ko)
        cols["status"].append("FullTime")
    return pl.DataFrame(cols)


def _teams() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "team_id": ["tA", "tB"],
            "team_name": ["Alpha FC", "Beta United"],
            "team_short_name": ["Alpha", "Beta"],
            "team_abbreviation": ["ALP", "BET"],
            "competition": ["mls", "mls"],
        }
    )


def _players() -> pl.DataFrame:
    return pl.DataFrame({"player_id": ["p1"], "player_name": ["Carlos Vela"]})


def _empty_df(cols) -> pl.DataFrame:
    return pl.DataFrame({c: [] for c in cols})


def _make_store() -> DataStore:
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 1, "2026", False),
        ("g3", T[2], "tA", "tB", 3, 0, "2026", False),
        # Future fixture (not yet played)
        ("fx_test", T[8], "tA", "tB", 0, 0, "2026", False),
    )
    team_xg_cols = [
        "game_id",
        "team_id",
        "date_time_utc",
        "goals_for",
        "goals_against",
        "xgoals_for",
        "xgoals_against",
        "is_home",
        "season_name",
    ]
    player_xg_cols = [
        "player_id",
        "game_id",
        "team_id",
        "date_time_utc",
        "goals",
        "xgoals",
        "minutes_played",
        "season_name",
    ]
    return DataStore.from_frames(
        games,
        _teams(),
        _players(),
        _empty_df(team_xg_cols),
        _empty_df(player_xg_cols),
    )


# ---------------------------------------------------------------------------
# Stub LLM
# ---------------------------------------------------------------------------


class StubChainResult:
    """Mimics the output of with_structured_output(schema, include_raw=True).ainvoke."""

    def __init__(self, parsed_obj):
        self._parsed = parsed_obj

    def get(self, key, default=None):
        if key == "parsed":
            return self._parsed
        if key == "raw":
            return _FakeAIMessage()
        if key == "parsing_error":
            return None
        return default


class _FakeAIMessage:
    usage_metadata = {"input_tokens": 10, "output_tokens": 20}


class StubStructuredChain:
    def __init__(self, return_obj):
        self._return_obj = return_obj

    async def ainvoke(self, messages):
        return StubChainResult(self._return_obj)


class StubLLM:
    """Stub LLM that returns fixed PlanOutput then NotesDraft."""

    def __init__(self, plan_obj, draft_obj):
        self._plan = plan_obj
        self._draft = draft_obj
        self._call_count = 0

    def with_structured_output(self, schema, **kwargs):
        self._call_count += 1
        from matchday.agent.state import NotesDraft, PlanOutput

        if schema is PlanOutput:
            return StubStructuredChain(self._plan)
        if schema is NotesDraft:
            return StubStructuredChain(self._draft)
        return StubStructuredChain(None)


# ---------------------------------------------------------------------------
# Stub search_fn
# ---------------------------------------------------------------------------

FAKE_FACT_1 = {
    "fact_id": "fx_test:TEAM_FORM:tA:aabbccdd",
    "fixture_id": "fx_test",
    "fact_type": "TEAM_FORM",
    "text": "Alpha FC is in good form.",
    "values": {"wins": 3},
    "display": {"wins": "3"},
    "qualifiers": ["last 5", "2026 season"],
    "salience": 0.8,
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
}
FAKE_FACT_2 = {
    "fact_id": "fx_test:HEAD_TO_HEAD:tA:tB:11223344",
    "fixture_id": "fx_test",
    "fact_type": "HEAD_TO_HEAD",
    "text": "Alpha FC leads the head-to-head series.",
    "values": {"team_a_wins": 2, "team_b_wins": 0, "draws": 1},
    "display": {"team_a_wins": "2"},
    "qualifiers": ["since 2013"],
    "salience": 0.6,
    "subjects": [
        {"kind": "team", "id": "tA", "name": "Alpha FC"},
        {"kind": "team", "id": "tB", "name": "Beta United"},
    ],
}


async def _stub_search(fixture_id: str, query: str, k: int) -> list[dict]:
    return [FAKE_FACT_1, FAKE_FACT_2]


# ---------------------------------------------------------------------------
# Build stub plan and draft objects
# ---------------------------------------------------------------------------


def _make_stub_plan():
    from matchday.agent.state import AnglePlan, PlanOutput

    return PlanOutput(
        angles=[
            AnglePlan(fact_type="TEAM_FORM", query="recent form"),
            AnglePlan(fact_type="HEAD_TO_HEAD", query="head to head"),
        ]
    )


def _make_stub_draft(label_map: dict[str, str] | None = None):
    """Return a NotesDraft using F1 and F2 labels."""
    from matchday.agent.state import Claim, NotesDraft

    return NotesDraft(
        fixture_id="fx_test",
        claims=[
            Claim(
                claim_id="c1",
                section="headline",
                text="Alpha FC enters the match in strong form.",
                fact_ids=["F1"],
            ),
            Claim(
                claim_id="c2",
                section="head_to_head",
                text="Alpha FC leads the head-to-head series against Beta United.",
                fact_ids=["F2"],
            ),
            Claim(
                claim_id="c3",
                section="context",
                text="This is a regular season match.",
                fact_ids=["F1", "F2"],
            ),
            Claim(
                claim_id="c4",
                section="form",
                text="Alpha FC has conceded only 1 goal in their last 3 games.",
                fact_ids=["F99"],  # unknown label -- must be preserved
            ),
        ],
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def run_async(coro):
    return asyncio.run(coro)


@pytest.fixture
def tmp_runs(tmp_path):
    return tmp_path / "runs"


def _run_smoke(tmp_runs):
    """Run the full graph with stub LLM and search_fn. Returns the final state."""
    from matchday.agent.graph import build_graph

    store = _make_store()
    plan_obj = _make_stub_plan()

    class CaptureLabelMapLLM:
        def __init__(self):
            self._plan = plan_obj
            self._call_count = 0
            self.last_draft = None

        def with_structured_output(self, schema, **kwargs):
            from matchday.agent.state import NotesDraft, PlanOutput

            if schema is PlanOutput:
                return StubStructuredChain(self._plan)
            if schema is NotesDraft:
                # Build draft once we know the labels don't matter for smoke test
                draft = _make_stub_draft()
                self.last_draft = draft
                return StubStructuredChain(draft)
            return StubStructuredChain(None)

    llm = CaptureLabelMapLLM()

    async def _run():
        graph = build_graph()
        team_names = {"tA": "Alpha FC", "tB": "Beta United"}
        config = {
            "configurable": {
                "store": store,
                "llm": llm,
                "search_fn": _stub_search,
                "team_names": team_names,
                "runs_dir": tmp_runs,
                "think": False,
                "num_ctx": 8192,
            }
        }
        from matchday.agent.state import AgentState

        initial: AgentState = {
            "fixture_id": "fx_test",
            "model_role": "small",
            "loop": False,
            "fixture": None,
            "angles": [],
            "retrieved_facts": [],
            "label_map": {},
            "draft": None,
            "verification": None,
            "revise_count": 0,
            "run_id": "test-run-001",
            "parse_failures": 0,
            "node_timings": {},
            "token_counts": [],
            "final_notes": None,
        }
        return await graph.ainvoke(initial, config=config)

    return asyncio.run(_run())


def test_smoke_graph_runs(tmp_runs):
    result = _run_smoke(tmp_runs)
    assert result["final_notes"] is not None
    assert "Alpha FC" in result["final_notes"]
    assert "Beta United" in result["final_notes"]


def test_smoke_run_log_written(tmp_runs):
    _run_smoke(tmp_runs)
    run_log = tmp_runs / "runs.jsonl"
    assert run_log.exists()
    lines = run_log.read_text().strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    # Check required fields
    for field in [
        "run_id",
        "fixture_id",
        "model",
        "think",
        "num_ctx",
        "loop",
        "node_timings",
        "token_counts",
        "parse_failures",
        "claims",
        "created_at",
    ]:
        assert field in record, f"Missing field: {field}"


def test_smoke_run_log_node_timings(tmp_runs):
    _run_smoke(tmp_runs)
    record = json.loads((tmp_runs / "runs.jsonl").read_text().strip())
    timings = record["node_timings"]
    for node in ["load_fixture", "plan", "retrieve", "draft", "finalize"]:
        assert node in timings, f"Missing timing for: {node}"


def test_smoke_token_counts(tmp_runs):
    result = _run_smoke(tmp_runs)
    # Stub LLM records tokens for plan and draft
    tokens = result.get("token_counts", [])
    nodes = {t["node"] for t in tokens}
    assert "plan" in nodes
    assert "draft" in nodes


def test_label_mapping_round_trip(tmp_runs):
    """F1 and F2 in draft claims are mapped to full fact_ids."""
    result = _run_smoke(tmp_runs)
    claims = result["draft"]["claims"]
    label_map = result["label_map"]
    # F1 and F2 must be mapped
    for claim in claims:
        for fid in claim["fact_ids"]:
            if fid.startswith("F") and fid[1:].isdigit():
                # Unknown label -- should be preserved as-is
                label_num = int(fid[1:])
                if label_num <= len(label_map):
                    # This was a known label, should be mapped to real fact_id
                    assert not fid.startswith("F"), f"Label {fid} was not mapped to a fact_id"


def test_unknown_label_preserved(tmp_runs):
    """F99 (unknown label) is preserved as-is so the verifier can flag it."""
    result = _run_smoke(tmp_runs)
    claims = result["draft"]["claims"]
    # Find the claim that had F99
    all_fact_ids = [fid for c in claims for fid in c["fact_ids"]]
    assert "F99" in all_fact_ids, "Unknown label F99 should be preserved in claim fact_ids"


def test_retrieved_facts_labeled(tmp_runs):
    """label_map has F1 and F2 pointing to the two fake facts."""
    result = _run_smoke(tmp_runs)
    label_map = result["label_map"]
    assert "F1" in label_map
    assert "F2" in label_map
    assert label_map["F1"] == FAKE_FACT_1["fact_id"]
    assert label_map["F2"] == FAKE_FACT_2["fact_id"]


def test_get_chat_model_reasoning_false_when_model_think_false():
    """get_chat_model must pass reasoning=False when MODEL_THINK is False.

    When MODEL_THINK=false (default), thinking/chain-of-thought must be
    disabled (reasoning=False).  The bug was reasoning=not model_think which
    set reasoning=True, enabling hundreds of hidden thinking tokens per call.
    """
    from unittest.mock import patch

    from matchday.agent import llm as llm_module

    captured = {}

    class FakeChatOllama:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    with patch.object(llm_module, "ChatOllama", FakeChatOllama):
        # Simulate MODEL_THINK=False (the default and the most common setting)
        llm_module.settings.model_think = False
        llm_module.get_chat_model("small")
        assert captured.get("reasoning") is False, (
            f"Expected reasoning=False when model_think=False, got {captured.get('reasoning')!r}"
        )

        # Sanity check: MODEL_THINK=True should give reasoning=True
        llm_module.settings.model_think = True
        llm_module.get_chat_model("small")
        assert captured.get("reasoning") is True


def test_get_chat_model_passes_seed():
    from matchday.agent.llm import get_chat_model

    assert get_chat_model("small").seed == 42
    assert get_chat_model("small", seed=43).seed == 43


def test_runrecord_schema():
    """RunRecord validates correctly with all required fields."""
    record = RunRecord(
        run_id="test-001",
        fixture_id="fx_test",
        model="small",
        think=False,
        num_ctx=8192,
        loop=False,
        node_timings={"load_fixture": 0.1, "plan": 0.5},
        token_counts=[{"node": "plan", "input_tokens": 100, "output_tokens": 50}],
        parse_failures=0,
        claims=[],
    )
    dumped = record.model_dump()
    assert dumped["fixture_id"] == "fx_test"
    assert "created_at" in dumped
    assert dumped["parse_failures"] == 0


def test_runrecord_has_git_sha_and_dirty():
    """RunRecord includes git_sha (non-empty string) and dirty (bool)."""
    record = RunRecord(
        run_id="test-002",
        fixture_id="fx_test",
        model="small",
        think=False,
        num_ctx=8192,
        loop=False,
        node_timings={},
        token_counts=[],
        parse_failures=0,
        claims=[],
    )
    dumped = record.model_dump()
    assert "git_sha" in dumped
    assert isinstance(dumped["git_sha"], str)
    assert len(dumped["git_sha"]) > 0
    assert "dirty" in dumped
    assert isinstance(dumped["dirty"], bool)


def test_runrecord_git_sha_explicit():
    """RunRecord accepts explicit git_sha and dirty overrides."""
    record = RunRecord(
        run_id="test-003",
        fixture_id="fx_test",
        model="small",
        think=False,
        num_ctx=8192,
        loop=False,
        node_timings={},
        token_counts=[],
        parse_failures=0,
        claims=[],
        git_sha="abc1234",
        dirty=True,
    )
    assert record.git_sha == "abc1234"
    assert record.dirty is True


async def _empty_search(fixture_id: str, query: str, k: int) -> list[dict]:
    """Stub search function that always returns empty."""
    return []


def _run_empty(tmp_runs):
    """Run the full graph with an empty search_fn. Returns the final state."""
    from matchday.agent.graph import build_graph

    store = _make_store()
    plan_obj = _make_stub_plan()

    class PlanOnlyLLM:
        def with_structured_output(self, schema, **kwargs):
            from matchday.agent.state import PlanOutput

            if schema is PlanOutput:
                return StubStructuredChain(plan_obj)
            return StubStructuredChain(None)

    async def _run():
        graph = build_graph()
        config = {
            "configurable": {
                "store": store,
                "llm": PlanOnlyLLM(),
                "search_fn": _empty_search,
                "team_names": {"tA": "Alpha FC", "tB": "Beta United"},
                "runs_dir": tmp_runs,
                "think": False,
                "num_ctx": 8192,
            }
        }
        from matchday.agent.state import AgentState

        initial: AgentState = {
            "fixture_id": "fx_test",
            "model_role": "small",
            "loop": False,
            "fixture": None,
            "angles": [],
            "retrieved_facts": [],
            "label_map": {},
            "draft": None,
            "verification": None,
            "revise_count": 0,
            "run_id": "test-empty-001",
            "parse_failures": 0,
            "node_timings": {},
            "token_counts": [],
            "error": None,
            "final_notes": None,
        }
        return await graph.ainvoke(initial, config=config)

    return asyncio.run(_run())


def test_empty_retrieval_sets_error(tmp_runs):
    """When retrieve returns no facts, the graph sets state['error']."""
    result = _run_empty(tmp_runs)
    assert result.get("error") is not None
    assert "No facts retrieved" in result["error"]


def test_empty_retrieval_no_final_notes(tmp_runs):
    """When retrieve returns no facts, final_notes is not set."""
    result = _run_empty(tmp_runs)
    assert not result.get("final_notes")


def test_empty_retrieval_no_run_log(tmp_runs):
    """When retrieve returns no facts, no run log is written."""
    _run_empty(tmp_runs)
    run_log = tmp_runs / "runs.jsonl"
    assert not run_log.exists(), "Run log should not be written when retrieval is empty"
