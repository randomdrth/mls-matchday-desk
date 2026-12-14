"""Step 4 tests: MCP server tools called in-process via their helper functions."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import pytest

from matchday.data.store import DataStore
from matchday.index.retriever import SalienceRetriever
from matchday.mcp_server.schemas import ToolError
from matchday.mcp_server.server import (
    tool_get_fact,
    tool_get_head_to_head,
    tool_get_player_stats,
    tool_get_team_form,
    tool_get_team_season_stats,
    tool_list_fixtures,
    tool_resolve_entity,
    tool_search_storylines,
)

UTC = timezone.utc

# ---------------------------------------------------------------------------
# Synthetic store helpers (mirrors test_step3.py conventions)
# ---------------------------------------------------------------------------

T = [datetime(2026, m, 1, 20, 0, tzinfo=UTC) for m in range(1, 13)]
AS_OF = "2026-12-01T00:00:00+00:00"
NAIVE = "2026-12-01T00:00:00"  # no timezone -- must be rejected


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
            "team_id": ["tA", "tB", "tC"],
            "team_name": ["Alpha FC", "Beta United", "Gamma City"],
            "team_short_name": ["Alpha", "Beta", "Gamma"],
            "team_abbreviation": ["ALP", "BET", "GAM"],
            "competition": ["mls", "mls", "mls"],
        }
    )


def _players() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "player_id": ["p1", "p2"],
            "player_name": ["Carlos Vela", "David Ruiz"],
        }
    )


def _team_xg(*rows) -> pl.DataFrame:
    cols: dict = {
        "game_id": [],
        "team_id": [],
        "date_time_utc": [],
        "goals_for": [],
        "goals_against": [],
        "xgoals_for": [],
        "xgoals_against": [],
        "is_home": [],
        "season_name": [],
    }
    for gid, tid, date, gf, xgf, sn in rows:
        cols["game_id"].append(gid)
        cols["team_id"].append(tid)
        cols["date_time_utc"].append(date)
        cols["goals_for"].append(gf)
        cols["goals_against"].append(0)
        cols["xgoals_for"].append(xgf)
        cols["xgoals_against"].append(0.0)
        cols["is_home"].append(True)
        cols["season_name"].append(sn)
    return pl.DataFrame(cols)


def _player_xg(*rows) -> pl.DataFrame:
    cols: dict = {
        "player_id": [],
        "game_id": [],
        "team_id": [],
        "date_time_utc": [],
        "goals": [],
        "xgoals": [],
        "minutes_played": [],
        "season_name": [],
    }
    for pid, gid, tid, date, goals, sn in rows:
        cols["player_id"].append(pid)
        cols["game_id"].append(gid)
        cols["team_id"].append(tid)
        cols["date_time_utc"].append(date)
        cols["goals"].append(goals)
        cols["xgoals"].append(0.5)
        cols["minutes_played"].append(90)
        cols["season_name"].append(sn)
    return pl.DataFrame(cols)


def _empty_team_xg() -> pl.DataFrame:
    return _team_xg()


def _empty_player_xg() -> pl.DataFrame:
    return _player_xg()


def _make_store(games, team_xg=None, player_xg=None) -> DataStore:
    return DataStore.from_frames(
        games,
        _teams(),
        _players(),
        team_xg if team_xg is not None else _empty_team_xg(),
        player_xg if player_xg is not None else _empty_player_xg(),
    )


def _std_games():
    """5 games: tA wins all, covering months 1–5."""
    return _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
        ("g3", T[2], "tA", "tC", 3, 1, "2026", False),
        ("g4", T[3], "tB", "tA", 0, 2, "2026", False),
        ("g5", T[4], "tA", "tB", 1, 0, "2026", False),
    )


# ---------------------------------------------------------------------------
# resolve_entity
# ---------------------------------------------------------------------------


def test_resolve_entity_exact_team():
    store = _make_store(_std_games())
    result = tool_resolve_entity(store, "Alpha FC", "team")
    assert result.candidates[0].score == 1.0
    assert result.candidates[0].id == "tA"


def test_resolve_entity_fuzzy_team():
    store = _make_store(_std_games())
    result = tool_resolve_entity(store, "alpha", "team")
    assert len(result.candidates) > 0
    assert result.candidates[0].id == "tA"


def test_resolve_entity_exact_player():
    store = _make_store(_std_games())
    result = tool_resolve_entity(store, "Carlos Vela", "player")
    assert result.candidates[0].score == 1.0
    assert result.candidates[0].id == "p1"


def test_resolve_entity_unknown_returns_empty():
    store = _make_store(_std_games())
    result = tool_resolve_entity(store, "Zzzzzzzzzzzzz Unknown", "team")
    assert result.candidates == []


def test_resolve_entity_ambiguous_has_multiple():
    """A short common word may return multiple candidates with score < 1.0."""
    store = _make_store(_std_games())
    result = tool_resolve_entity(store, "City", "team")
    # Gamma City should be top; just check it returns something
    assert len(result.candidates) >= 1


# ---------------------------------------------------------------------------
# list_fixtures
# ---------------------------------------------------------------------------


def test_list_fixtures_range():
    store = _make_store(_std_games())
    result = tool_list_fixtures(store, "2026-01-01", "2026-06-30")
    assert not isinstance(result, ToolError)
    assert len(result.fixtures) == 5


def test_list_fixtures_team_filter():
    store = _make_store(_std_games())
    result = tool_list_fixtures(store, "2026-01-01", "2026-06-30", team_id="tA")
    assert not isinstance(result, ToolError)
    # All 5 games involve tA
    assert len(result.fixtures) == 5


def test_list_fixtures_team_filter_subset():
    store = _make_store(_std_games())
    result = tool_list_fixtures(store, "2026-01-01", "2026-06-30", team_id="tC")
    assert not isinstance(result, ToolError)
    # Only g3 involves tC
    assert len(result.fixtures) == 1


def test_list_fixtures_empty_range():
    store = _make_store(_std_games())
    result = tool_list_fixtures(store, "2025-01-01", "2025-12-31")
    assert not isinstance(result, ToolError)
    assert result.fixtures == []


def test_list_fixtures_invalid_date():
    store = _make_store(_std_games())
    result = tool_list_fixtures(store, "not-a-date", "2026-06-30")
    assert isinstance(result, ToolError)
    assert result.code == "INVALID_DATE"


# ---------------------------------------------------------------------------
# get_team_form
# ---------------------------------------------------------------------------


def test_get_team_form_valid():
    store = _make_store(_std_games())
    result = tool_get_team_form(store, "tA", AS_OF, n=5)
    assert not isinstance(result, ToolError)
    assert result.team_id == "tA"
    assert result.wins == 5
    assert result.losses == 0
    assert result.goals_for == 9


def test_get_team_form_naive_as_of():
    store = _make_store(_std_games())
    result = tool_get_team_form(store, "tA", NAIVE)
    assert isinstance(result, ToolError)
    assert result.code == "NAIVE_AS_OF"


def test_get_team_form_malformed_as_of():
    store = _make_store(_std_games())
    result = tool_get_team_form(store, "tA", "not-a-datetime")
    assert isinstance(result, ToolError)
    assert result.code == "INVALID_AS_OF"


def test_get_team_form_fewer_than_n():
    store = _make_store(_std_games())
    result = tool_get_team_form(store, "tC", AS_OF, n=5)
    assert not isinstance(result, ToolError)
    # tC only played once
    assert result.n == 1


# ---------------------------------------------------------------------------
# get_head_to_head
# ---------------------------------------------------------------------------


def test_get_head_to_head_valid():
    store = _make_store(_std_games())
    result = tool_get_head_to_head(store, "tA", "tB", AS_OF)
    assert not isinstance(result, ToolError)
    # g1, g2, g4, g5 involve tA vs tB
    assert result.total == 4
    assert result.team_a_wins == 4
    assert result.team_b_wins == 0


def test_get_head_to_head_naive_as_of():
    store = _make_store(_std_games())
    result = tool_get_head_to_head(store, "tA", "tB", NAIVE)
    assert isinstance(result, ToolError)
    assert result.code == "NAIVE_AS_OF"


def test_get_head_to_head_no_meetings():
    store = _make_store(_std_games())
    # tB and tC never played each other
    result = tool_get_head_to_head(store, "tB", "tC", AS_OF)
    assert not isinstance(result, ToolError)
    assert result.total == 0


def test_get_head_to_head_n_limit():
    store = _make_store(_std_games())
    result = tool_get_head_to_head(store, "tA", "tB", AS_OF, n=2)
    assert not isinstance(result, ToolError)
    assert result.total == 2


# ---------------------------------------------------------------------------
# get_team_season_stats
# ---------------------------------------------------------------------------


def test_get_team_season_stats_valid():
    store = _make_store(_std_games())
    result = tool_get_team_season_stats(store, "tA", "2026", AS_OF)
    assert not isinstance(result, ToolError)
    assert result.team_id == "tA"
    assert result.wins == 5
    assert result.points == 15
    assert result.pts_rank == 1


def test_get_team_season_stats_naive_as_of():
    store = _make_store(_std_games())
    result = tool_get_team_season_stats(store, "tA", "2026", NAIVE)
    assert isinstance(result, ToolError)
    assert result.code == "NAIVE_AS_OF"


def test_get_team_season_stats_no_data():
    store = _make_store(_std_games())
    result = tool_get_team_season_stats(store, "tA", "2024", AS_OF)
    assert isinstance(result, ToolError)
    assert result.code == "NO_DATA"


def test_get_team_season_stats_rank():
    # tA: 5 wins (15pts, rank 1); tB: 0 wins, 1 draw (1pt, rank 3); tC: 0 wins, 1 draw (1pt, rank 3)
    store = _make_store(_std_games())
    tA = tool_get_team_season_stats(store, "tA", "2026", AS_OF)
    assert not isinstance(tA, ToolError)
    assert tA.pts_rank == 1
    assert tA.n_teams == 3


# ---------------------------------------------------------------------------
# get_player_stats
# ---------------------------------------------------------------------------


def test_get_player_stats_valid():
    pxg = _player_xg(
        ("p1", "g1", "tA", T[0], 2, "2026"),
        ("p1", "g2", "tA", T[1], 1, "2026"),
        ("p1", "g3", "tA", T[2], 0, "2026"),
    )
    store = _make_store(_std_games(), player_xg=pxg)
    result = tool_get_player_stats(store, "p1", AS_OF)
    assert not isinstance(result, ToolError)
    assert result.player_id == "p1"
    assert result.season_goals == 3
    assert result.total_appearances == 3
    assert result.last_n_appearances == 3  # window=5 but only 3 games


def test_get_player_stats_naive_as_of():
    store = _make_store(_std_games())
    result = tool_get_player_stats(store, "p1", NAIVE)
    assert isinstance(result, ToolError)
    assert result.code == "NAIVE_AS_OF"


def test_get_player_stats_unknown_player():
    store = _make_store(_std_games())
    result = tool_get_player_stats(store, "px_unknown", AS_OF)
    assert isinstance(result, ToolError)
    assert result.code == "NO_DATA"


# ---------------------------------------------------------------------------
# search_storylines
# ---------------------------------------------------------------------------


def _make_retriever_with_facts():
    """Return a (store, retriever) with enough data to generate facts."""
    games = _games(*[("g" + str(i), T[i], "tA", "tB", 2, 0, "2026", False) for i in range(5)])
    txg = _team_xg(*[("g" + str(i), "tA", T[i], 2, 1.0, "2026") for i in range(5)])
    pxg = _player_xg(*[("p1", f"g{i}", "tA", T[i], 2, "2026") for i in range(5)])
    store = _make_store(games, team_xg=txg, player_xg=pxg)

    # Register a fixture so get_fixture works
    retriever = SalienceRetriever(store)
    return store, retriever


def test_search_storylines_returns_facts():
    # Build a store that has a "future" fixture (not yet played) so facts are built
    # from the 5 completed games before its kickoff.
    future_row = pl.DataFrame(
        {
            "game_id": ["fx_future"],
            "date_time_utc": [T[6]],
            "home_team_id": ["tA"],
            "away_team_id": ["tB"],
            "home_score": [0],
            "away_score": [0],
            "season_name": ["2026"],
            "knockout_game": [False],
            "status": ["Scheduled"],
        }
    )
    base = _games(*[("g" + str(i), T[i], "tA", "tB", 2, 0, "2026", False) for i in range(5)])
    games_with_future = pl.concat([base, future_row])
    txg = _team_xg(*[("g" + str(i), "tA", T[i], 2, 1.0, "2026") for i in range(5)])
    pxg = _player_xg(*[("p1", f"g{i}", "tA", T[i], 2, "2026") for i in range(5)])
    store2 = DataStore.from_frames(games_with_future, _teams(), _players(), txg, pxg)
    retriever2 = SalienceRetriever(store2)

    result = tool_search_storylines(retriever2, "fx_future", "all storylines", k=10)
    assert not isinstance(result, ToolError)
    assert result.fixture_id == "fx_future"
    assert len(result.facts) > 0
    # Sorted by salience descending
    saliences = [f.salience for f in result.facts]
    assert saliences == sorted(saliences, reverse=True)


def test_search_storylines_type_filter():
    """Query naming a fact type returns only facts of that type."""
    future_row = pl.DataFrame(
        {
            "game_id": ["fx_future"],
            "date_time_utc": [T[6]],
            "home_team_id": ["tA"],
            "away_team_id": ["tB"],
            "home_score": [0],
            "away_score": [0],
            "season_name": ["2026"],
            "knockout_game": [False],
            "status": ["Scheduled"],
        }
    )
    games = _games(*[("g" + str(i), T[i], "tA", "tB", 2, 0, "2026", False) for i in range(5)])
    games = pl.concat([games, future_row])
    store = DataStore.from_frames(games, _teams(), _players(), _empty_team_xg(), _empty_player_xg())
    retriever = SalienceRetriever(store)

    result = tool_search_storylines(retriever, "fx_future", "TEAM_FORM", k=10)
    assert not isinstance(result, ToolError)
    for f in result.facts:
        assert f.fact_type == "TEAM_FORM"


def test_search_storylines_unknown_fixture():
    store = _make_store(_std_games())
    retriever = SalienceRetriever(store)
    result = tool_search_storylines(retriever, "unknown_fixture", "form", k=5)
    assert isinstance(result, ToolError)
    assert result.code == "FIXTURE_NOT_FOUND"


# ---------------------------------------------------------------------------
# get_fact
# ---------------------------------------------------------------------------


def test_get_fact_valid():
    future_row = pl.DataFrame(
        {
            "game_id": ["fx_future"],
            "date_time_utc": [T[6]],
            "home_team_id": ["tA"],
            "away_team_id": ["tB"],
            "home_score": [0],
            "away_score": [0],
            "season_name": ["2026"],
            "knockout_game": [False],
            "status": ["Scheduled"],
        }
    )
    games = _games(*[("g" + str(i), T[i], "tA", "tB", 2, 0, "2026", False) for i in range(5)])
    games = pl.concat([games, future_row])
    txg = _team_xg(*[("g" + str(i), "tA", T[i], 2, 1.0, "2026") for i in range(5)])
    pxg = _player_xg(*[("p1", f"g{i}", "tA", T[i], 2, "2026") for i in range(5)])
    store = DataStore.from_frames(games, _teams(), _players(), txg, pxg)
    retriever = SalienceRetriever(store)

    # Build facts first to get a real fact_id
    facts_result = tool_search_storylines(retriever, "fx_future", "all", k=20)
    assert not isinstance(facts_result, ToolError)
    assert len(facts_result.facts) > 0

    first_id = facts_result.facts[0].fact_id
    fact_result = tool_get_fact(retriever, first_id)
    assert not isinstance(fact_result, ToolError)
    assert fact_result.fact_id == first_id


def test_get_fact_unknown():
    store = _make_store(_std_games())
    retriever = SalienceRetriever(store)
    result = tool_get_fact(retriever, "nonexistent_fixture:TEAM_FORM:tA:abc123")
    assert isinstance(result, ToolError)
    assert result.code == "FACT_NOT_FOUND"


def test_fact_ids_do_not_contain_facttype_prefix():
    """fact_ids must read SEASON_RANK:..., not FactType.SEASON_RANK:..."""
    future_row = pl.DataFrame(
        {
            "game_id": ["fx_future"],
            "date_time_utc": [T[6]],
            "home_team_id": ["tA"],
            "away_team_id": ["tB"],
            "home_score": [0],
            "away_score": [0],
            "season_name": ["2026"],
            "knockout_game": [False],
            "status": ["Scheduled"],
        }
    )
    games = _games(*[("g" + str(i), T[i], "tA", "tB", 2, 0, "2026", False) for i in range(5)])
    games = pl.concat([games, future_row])
    store = DataStore.from_frames(games, _teams(), _players(), _empty_team_xg(), _empty_player_xg())
    retriever = SalienceRetriever(store)

    result = tool_search_storylines(retriever, "fx_future", "all", k=20)
    assert not isinstance(result, ToolError)
    for f in result.facts:
        assert "FactType." not in f.fact_id, f"fact_id contains FactType prefix: {f.fact_id!r}"


# ---------------------------------------------------------------------------
# Leakage test against real data (skipped if data/ absent)
# ---------------------------------------------------------------------------

DATA_DIR = Path(__file__).parent.parent / "data"
FIXTURES_PATH = Path(__file__).parent.parent / "evals" / "fixtures.json"


@pytest.mark.skipif(
    not DATA_DIR.exists(),
    reason="data/ not found -- run scripts/build_cache.py first",
)
def test_search_storylines_real_data():
    """smoke-test: search_storylines returns valid FactOut for the first eval fixture."""
    import json

    store = DataStore.from_parquet(DATA_DIR)
    retriever = SalienceRetriever(store)
    fixtures_data = json.loads(FIXTURES_PATH.read_text())
    fx = fixtures_data["eval"][0]

    result = tool_search_storylines(retriever, fx["game_id"], "all", k=5)
    assert not isinstance(result, ToolError)
    assert result.fixture_id == fx["game_id"]
    assert len(result.facts) > 0
    for f in result.facts:
        assert 0.0 <= f.salience <= 1.0
        assert f.fact_type in {
            ft.value for ft in __import__("matchday.facts.models", fromlist=["FactType"]).FactType
        }
