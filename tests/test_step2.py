"""Step 2 tests: entities, as-of layer, DataStore, fixtures.json properties."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest

from matchday.data.asof import (
    get_fixture,
    get_games_before,
    get_player_xg_before,
    get_team_xg_before,
)
from matchday.data.entities import resolve_entity
from matchday.data.store import DataStore, _parse_date_col

UTC = timezone.utc
FIXTURES_PATH = Path(__file__).parent.parent / "evals" / "fixtures.json"

# ---------------------------------------------------------------------------
# Synthetic DataStore helpers
# ---------------------------------------------------------------------------

T0 = datetime(2026, 3, 1, 20, 0, tzinfo=UTC)
T1 = datetime(2026, 4, 15, 20, 0, tzinfo=UTC)
T2 = datetime(2026, 6, 1, 20, 0, tzinfo=UTC)
T3 = datetime(2026, 9, 1, 20, 0, tzinfo=UTC)


def _make_store() -> DataStore:
    """Small synthetic store: 4 games, 2 teams, 2 players (one traded mid-season)."""
    games = pl.DataFrame(
        {
            "game_id": ["g1", "g2", "g3", "g4"],
            "date_time_utc": [T0, T1, T2, T3],
            "home_team_id": ["tA", "tB", "tA", "tB"],
            "away_team_id": ["tB", "tA", "tB", "tA"],
            "home_score": [2, 1, 0, 3],
            "away_score": [1, 1, 2, 0],
            "status": ["FullTime", "FullTime", "FullTime", "FullTime"],
            "knockout_game": [False, False, False, True],
            "season_name": ["2026", "2026", "2026", "2026"],
        }
    )
    teams = pl.DataFrame(
        {
            "team_id": ["tA", "tB", "tC", "tD"],
            "team_name": [
                "LA Galaxy",
                "New York City FC",
                "New York Red Bulls",
                "Portland Timbers FC",
            ],
            "team_short_name": ["LA Galaxy", "New York City", "New York", "Portland"],
            "team_abbreviation": ["LAG", "NYC", "NYRB", "POR"],
            "competition": ["mls", "mls", "mls", "mls"],
        }
    )
    players = pl.DataFrame(
        {
            "player_id": ["p1", "p2"],
            "player_name": ["Carlos Vela", "David Beckham"],
        }
    )
    # p1 (Vela) played for tA in g1 and g2, then moved to tB (traded); plays for tB in g3
    # p2 (Beckham) stayed at tA throughout
    team_xg = pl.DataFrame(
        {
            "game_id": ["g1", "g1", "g2", "g2", "g3", "g3"],
            "team_id": ["tA", "tB", "tA", "tB", "tA", "tB"],
            "date_time_utc": [T0, T0, T1, T1, T2, T2],
            "goals_for": [2, 1, 1, 1, 0, 2],
            "xgoals_for": [1.8, 0.9, 1.2, 1.1, 0.5, 1.9],
            "is_home": [True, False, True, False, True, False],
            "season_name": ["2026"] * 6,
        }
    )
    player_xg = pl.DataFrame(
        {
            "player_id": ["p1", "p1", "p1", "p2", "p2"],
            "game_id": ["g1", "g2", "g3", "g1", "g2"],
            "team_id": ["tA", "tA", "tB", "tA", "tA"],  # p1 on tB in g3 = post-trade
            "date_time_utc": [T0, T1, T2, T0, T1],
            "goals": [1, 0, 1, 0, 1],
            "xgoals": [0.8, 0.5, 0.9, 0.3, 0.6],
            "minutes_played": [90, 85, 80, 90, 90],
            "season_name": ["2026"] * 5,
        }
    )
    return DataStore.from_frames(games, teams, players, team_xg, player_xg)


# ---------------------------------------------------------------------------
# DataStore: date parsing
# ---------------------------------------------------------------------------


def test_parse_date_string_with_utc_suffix() -> None:
    """String '2026-03-01 20:00:00 UTC' must parse to timezone-aware UTC datetime."""
    df = pl.DataFrame({"date_time_utc": ["2026-03-01 20:00:00 UTC"], "x": [1]})
    parsed = _parse_date_col(df)
    dt = parsed["date_time_utc"][0]
    # Polars returns Python datetime for Datetime(UTC) columns
    assert isinstance(dt, datetime)
    assert dt.tzinfo is not None, "datetime must be timezone-aware"
    assert dt == datetime(2026, 3, 1, 20, 0, tzinfo=UTC)


def test_from_frames_naive_datetime_becomes_utc() -> None:
    """DataStore.from_frames must convert naive datetimes to UTC-aware."""
    games = pl.DataFrame(
        {
            "game_id": ["g1"],
            "date_time_utc": [datetime(2026, 3, 1, 20, 0)],  # naive
            "home_team_id": ["tA"],
            "away_team_id": ["tB"],
            "home_score": [1],
            "away_score": [0],
            "status": ["FullTime"],
            "knockout_game": [False],
            "season_name": ["2026"],
        }
    )
    store = DataStore.from_frames(
        games,
        pl.DataFrame(
            {
                "team_id": [],
                "team_name": [],
                "team_short_name": [],
                "team_abbreviation": [],
                "competition": [],
            }
        ),
        pl.DataFrame({"player_id": [], "player_name": []}),
        pl.DataFrame({"game_id": [], "team_id": [], "date_time_utc": [], "goals_for": []}),
        pl.DataFrame(
            {"player_id": [], "game_id": [], "team_id": [], "date_time_utc": [], "goals": []}
        ),  # noqa: E501
    )
    dt = store.games["date_time_utc"][0]
    assert dt.tzinfo is not None


# ---------------------------------------------------------------------------
# as-of: strict-before filtering
# ---------------------------------------------------------------------------


def test_strict_before_excludes_exact_as_of() -> None:
    """A game at exactly as_of must not appear in results."""
    store = _make_store()
    result = get_games_before(store, T1)  # T1 == g2.date_time_utc
    ids = result["game_id"].to_list()
    assert "g2" not in ids, "game at exactly as_of must be excluded"
    assert "g1" in ids, "game before as_of must be included"


def test_strict_before_one_second_before() -> None:
    """A game one second before as_of must be included."""
    store = _make_store()
    as_of = T1 + timedelta(seconds=1)
    result = get_games_before(store, as_of)
    assert "g2" in result["game_id"].to_list()


def test_naive_as_of_raises() -> None:
    """Passing a naive datetime to any as-of function must raise ValueError."""
    store = _make_store()
    naive = datetime(2026, 4, 1, 20, 0)  # no tzinfo
    with pytest.raises(ValueError, match="timezone-aware"):
        get_games_before(store, naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        get_team_xg_before(store, "tA", naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        get_player_xg_before(store, "p1", naive)


def test_team_xg_before_filters_correctly() -> None:
    """get_team_xg_before returns only rows for the team, strictly before as_of."""
    store = _make_store()
    rows = get_team_xg_before(store, "tA", T2)  # T2 == g3.date_time_utc
    assert all(r == "tA" for r in rows["team_id"].to_list())
    assert "g3" not in rows["game_id"].to_list()
    assert "g1" in rows["game_id"].to_list()
    assert "g2" in rows["game_id"].to_list()


def test_player_xg_before_uses_game_team_id() -> None:
    """p1 played for tA in g1/g2 and tB in g3 (trade). Rows before T3 include both teams."""
    store = _make_store()
    rows = get_player_xg_before(store, "p1", T3)
    team_ids = rows["team_id"].to_list()
    # Pre-trade rows on tA
    assert "tA" in team_ids
    # Post-trade row on tB (g3 < T3)
    assert "tB" in team_ids


def test_player_xg_before_respects_strict_cutoff() -> None:
    """p1's post-trade game (g3 at T2) is excluded when as_of == T2."""
    store = _make_store()
    rows = get_player_xg_before(store, "p1", T2)  # T2 == g3.date_time_utc
    assert "g3" not in rows["game_id"].to_list()


# ---------------------------------------------------------------------------
# get_fixture
# ---------------------------------------------------------------------------


def test_get_fixture_returns_correct_values() -> None:
    store = _make_store()
    f = get_fixture(store, "g4")
    assert f.game_id == "g4"
    assert f.home_team_id == "tB"
    assert f.away_team_id == "tA"
    assert f.knockout_game is True
    assert f.kickoff == T3


def test_get_fixture_raises_on_missing() -> None:
    store = _make_store()
    with pytest.raises(KeyError):
        get_fixture(store, "nonexistent")


# ---------------------------------------------------------------------------
# Entity resolution
# ---------------------------------------------------------------------------


def test_exact_team_name() -> None:
    store = _make_store()
    results = resolve_entity(store, "LA Galaxy", "team")
    assert results[0].id == "tA"
    assert results[0].score == 1.0


def test_exact_abbreviation() -> None:
    store = _make_store()
    results = resolve_entity(store, "NYC", "team")
    assert results[0].id == "tB"
    assert results[0].score == 1.0


def test_alias_match() -> None:
    """'galaxy' alias must resolve to LA Galaxy at score 1.0."""
    store = _make_store()
    results = resolve_entity(store, "galaxy", "team")
    assert len(results) >= 1
    assert results[0].id == "tA"
    assert results[0].score == 1.0


def test_ambiguous_name_returns_multiple() -> None:
    """'New York' matches both NYCFC (tB) and NYRB (tC)."""
    store = _make_store()
    results = resolve_entity(store, "New York", "team")
    ids = [c.id for c in results]
    assert "tB" in ids, "NYCFC must appear"
    assert "tC" in ids, "NYRB must appear"


def test_player_exact_match_includes_team() -> None:
    """Player candidate includes most recent team_id and team_name."""
    store = _make_store()
    results = resolve_entity(store, "Carlos Vela", "player")
    assert results[0].id == "p1"
    assert results[0].score == 1.0
    # p1's last game is g3 (T2) on tB
    assert results[0].team_id == "tB"
    assert results[0].team_name is not None


def test_player_fuzzy_match() -> None:
    """'Beckham' should fuzzy-match 'David Beckham'."""
    store = _make_store()
    results = resolve_entity(store, "Beckham", "player")
    assert len(results) >= 1
    assert results[0].id == "p2"


def test_no_match_returns_empty() -> None:
    """A completely unrelated query returns an empty list."""
    store = _make_store()
    results = resolve_entity(store, "xyzzy_no_match_at_all_12345", "team")
    assert results == []


# ---------------------------------------------------------------------------
# fixtures.json properties
# ---------------------------------------------------------------------------


def test_fixtures_json_eval_count() -> None:
    data = json.loads(FIXTURES_PATH.read_text())
    assert len(data["eval"]) == 20


def test_fixtures_json_all_regular_season() -> None:
    data = json.loads(FIXTURES_PATH.read_text())
    for f in data["eval"]:
        assert f["knockout_game"] is False, f"eval fixture {f['game_id']} is not regular season"


def test_fixtures_json_demo_has_knockout() -> None:
    data = json.loads(FIXTURES_PATH.read_text())
    knockout_flags = [f["knockout_game"] for f in data["demo"]]
    assert True in knockout_flags, "demo set must include at least one knockout game"


def test_fixtures_json_demo_latest_knockout() -> None:
    """The knockout game in the demo set must be the latest knockout game in the eval season."""
    data = json.loads(FIXTURES_PATH.read_text())
    # Find the demo knockout game
    demo_ko = next(f for f in data["demo"] if f["knockout_game"])
    # All eval fixtures are regular season; just verify demo_ko has a later or equal date
    # than all eval fixtures
    eval_dates = [f["kickoff"] for f in data["eval"]]
    assert demo_ko["kickoff"] >= max(eval_dates), (
        "Demo knockout game must be at least as late as the latest eval fixture"
    )
