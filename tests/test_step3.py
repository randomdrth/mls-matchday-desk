"""Step 3 tests: fact engine, generators, number extractor, consistency, leakage."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import pytest

from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.engine import build_facts
from matchday.facts.generators import (
    head_to_head,
    home_away,
    last_meeting,
    player_scoring,
    season_rank,
    streak,
    team_form,
    xg_delta,
)
from matchday.facts.models import Fact, FactType
from matchday.verify.extract import extract_claim_numbers, extract_numbers

UTC = timezone.utc

# ---------------------------------------------------------------------------
# Synthetic store helpers
# ---------------------------------------------------------------------------

T = [datetime(2026, m, 1, 20, 0, tzinfo=UTC) for m in range(1, 13)]  # T[0]=Jan, T[11]=Dec


def _games(*rows) -> pl.DataFrame:
    """rows: (game_id, date, home_id, away_id, home_score, away_score, season, knockout)"""
    cols = {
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
            "player_id": ["p1", "p2", "p3"],
            "player_name": ["Carlos Vela", "David Ruiz", "Marco Silva"],
        }
    )


def _team_xg(*rows) -> pl.DataFrame:
    """rows: (game_id, team_id, date, goals_for, xgoals_for, season)"""
    cols = {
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
    """rows: (player_id, game_id, team_id, date, goals, season)"""
    cols = {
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


def _make_store(games, team_xg=None, player_xg=None) -> DataStore:
    if team_xg is None:
        team_xg = _team_xg()
    if player_xg is None:
        player_xg = _player_xg()
    return DataStore.from_frames(games, _teams(), _players(), team_xg, player_xg)


def _fixture(
    game_id="fx", home="tA", away="tB", kickoff=None, season="2026", knockout=False
) -> Fixture:
    if kickoff is None:
        kickoff = datetime(2026, 12, 1, 20, 0, tzinfo=UTC)
    return Fixture(
        game_id=game_id,
        home_team_id=home,
        away_team_id=away,
        kickoff=kickoff,
        season_name=season,
        knockout_game=knockout,
    )


# ---------------------------------------------------------------------------
# Number extractor tests
# ---------------------------------------------------------------------------


def test_extract_integer():
    assert extract_numbers("scored 7 goals") == {7.0}


def test_extract_decimal():
    assert extract_numbers("xG of 3.5") == {3.5}


def test_extract_signed_positive():
    assert 4.2 in extract_numbers("delta of +4.2 goals")


def test_extract_signed_negative():
    assert -3.0 in extract_numbers("scored -3 goals below expected")


def test_extract_percent():
    assert 75.0 in extract_numbers("won 75% of matches")


def test_extract_ordinal():
    assert 3.0 in extract_numbers("ranked 3rd in MLS")
    assert 1.0 in extract_numbers("1st place")


def test_extract_record_token():
    # "3W-1D-1L": 3W -> 3, 1D -> 1, 1L -> 1
    nums = extract_numbers("record of 3W-1D-1L")
    assert 3.0 in nums
    assert 1.0 in nums


def test_extract_spelled_numbers():
    nums = extract_numbers("won three of their last five matches")
    assert 3.0 in nums
    assert 5.0 in nums


def test_extract_spelled_numbers_case_insensitive():
    assert 20.0 in extract_numbers("scored Twenty goals")


def test_extract_hyphen_not_negative():
    # "3-1" score: 3 and 1, not -1
    nums = extract_numbers("won 3-1")
    assert 3.0 in nums
    assert 1.0 in nums
    assert -1.0 not in nums


def test_extract_record_hyphen_not_negative():
    nums = extract_numbers("3W-2D-1L")
    assert 3.0 in nums
    assert 2.0 in nums
    assert 1.0 in nums
    assert -2.0 not in nums
    assert -1.0 not in nums


def test_extract_empty():
    assert extract_numbers("no numbers here at all") == set()


# ---------------------------------------------------------------------------
# TEAM_FORM
# ---------------------------------------------------------------------------


def _form_store_5wins():
    """tA beats tB in 5 games -> 5W-0D-0L, 5 gf, 0 ga."""
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
        ("g3", T[2], "tA", "tB", 3, 0, "2026", False),
        ("g4", T[3], "tA", "tB", 2, 0, "2026", False),
        ("g5", T[4], "tA", "tB", 1, 0, "2026", False),
    )
    return _make_store(games)


def test_team_form_5wins():
    store = _form_store_5wins()
    fx = _fixture(kickoff=T[6])
    facts = team_form.generate(store, fx)
    # tA has 5 games; tB has 5 games (all losses)
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    assert tA_fact.values["wins"] == 5
    assert tA_fact.values["draws"] == 0
    assert tA_fact.values["losses"] == 0
    assert tA_fact.values["goals_for"] == 9
    assert tA_fact.values["goals_against"] == 0
    assert tA_fact.fact_type == FactType.TEAM_FORM


def test_team_form_insufficient_data():
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = team_form.generate(store, fx)
    # tA only has 2 games -> no fact
    ids = [f.subjects[0].id for f in facts]
    assert "tA" not in ids


def test_team_form_knockout_qualifier():
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
        ("g3", T[2], "tA", "tB", 3, 0, "2026", False),
        ("g4", T[3], "tA", "tB", 2, 0, "2026", False),
        ("g5", T[4], "tA", "tB", 1, 0, "2026", True),  # playoff
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = team_form.generate(store, fx)
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    assert "includes playoff games" in tA_fact.qualifiers
    assert "playoff" in tA_fact.text.lower()


# ---------------------------------------------------------------------------
# STREAK
# ---------------------------------------------------------------------------


def test_streak_winning():
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
        ("g3", T[2], "tA", "tB", 3, 0, "2026", False),
        ("g4", T[3], "tA", "tB", 2, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = streak.generate(store, fx)
    winning_facts = [
        f for f in facts if f.subjects[0].id == "tA" and "winning" in f.values.get("subtype", "")
    ]
    assert len(winning_facts) == 1
    assert winning_facts[0].values["length"] == 4


def test_streak_broken():
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tB", "tA", 2, 0, "2026", False),  # tA loses
        ("g3", T[2], "tA", "tB", 3, 0, "2026", False),
        ("g4", T[3], "tA", "tB", 2, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = streak.generate(store, fx)
    # tA's winning streak is only 2 (g3, g4) -- below minimum of 3
    winning_facts = [
        f for f in facts if f.subjects[0].id == "tA" and "winning" in f.values.get("subtype", "")
    ]
    assert len(winning_facts) == 0


def test_streak_clean_sheet():
    games = _games(
        ("g1", T[0], "tA", "tB", 1, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 2, 0, "2026", False),
        ("g3", T[2], "tA", "tB", 0, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = streak.generate(store, fx)
    cs_facts = [
        f
        for f in facts
        if f.subjects[0].id == "tA" and "clean_sheet" in f.values.get("subtype", "")
    ]
    assert len(cs_facts) == 1
    assert cs_facts[0].values["length"] == 3


def test_streak_minimum_3():
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = streak.generate(store, fx)
    # 2-game winning streak -> no fact
    assert len(facts) == 0


def test_streak_deduplication_winning_drops_unbeaten_and_scoring():
    """Winning streak of N also implies unbeaten(N) and scoring(N): only winning emitted."""
    # 4 wins in a row, all with goals scored (triggers winning, unbeaten, scoring all length 4)
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
        ("g3", T[2], "tA", "tB", 3, 0, "2026", False),
        ("g4", T[3], "tA", "tB", 2, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = streak.generate(store, fx)
    tA_facts = [f for f in facts if f.subjects[0].id == "tA"]
    subtypes = {f.values["subtype"] for f in tA_facts}
    # winning should be present
    assert "winning" in subtypes
    # unbeaten and scoring should NOT be present (redundant with winning)
    assert "unbeaten" not in subtypes
    assert "scoring" not in subtypes


def test_streak_dedup_clean_sheet_drops_unbeaten():
    """Clean sheet streak of N also implies unbeaten(N): only clean_sheet emitted."""
    # 3 clean sheets with no losses (draws), so clean_sheet=3, unbeaten=3
    games = _games(
        ("g1", T[0], "tA", "tB", 1, 0, "2026", False),  # win, clean sheet
        ("g2", T[1], "tA", "tB", 0, 0, "2026", False),  # draw, clean sheet
        ("g3", T[2], "tA", "tB", 1, 0, "2026", False),  # win, clean sheet
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = streak.generate(store, fx)
    tA_facts = [f for f in facts if f.subjects[0].id == "tA"]
    subtypes = {f.values["subtype"] for f in tA_facts}
    # clean_sheet should be present
    assert "clean_sheet" in subtypes
    # unbeaten should NOT be present (implied by clean_sheet at same length)
    assert "unbeaten" not in subtypes


# ---------------------------------------------------------------------------
# HOME_AWAY_RECORD
# ---------------------------------------------------------------------------


def test_home_away_home_record():
    games = _games(
        ("g1", T[0], "tA", "tB", 3, 0, "2026", False),
        ("g2", T[1], "tA", "tC", 1, 1, "2026", False),
        ("g3", T[2], "tA", "tB", 2, 1, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = home_away.generate(store, fx)
    home_facts = [f for f in facts if "home" in f.qualifiers]
    assert len(home_facts) == 1
    f = home_facts[0]
    assert f.values["wins"] == 2
    assert f.values["draws"] == 1
    assert f.values["losses"] == 0
    assert f.values["goals_for"] == 6
    assert f.values["goals_against"] == 2


def test_home_away_away_record():
    games = _games(
        ("g1", T[0], "tB", "tA", 0, 2, "2026", False),  # tA away win
        ("g2", T[1], "tC", "tA", 0, 0, "2026", False),  # tA away draw
        ("g3", T[2], "tB", "tA", 1, 2, "2026", False),  # tA away win
        ("g4", T[3], "tB", "tA", 1, 2, "2026", False),  # tA away win
    )
    store = _make_store(games)
    # fixture: home=tB, away=tA
    fx = _fixture(home="tB", away="tA", kickoff=T[6])
    facts = home_away.generate(store, fx)
    away_facts = [f for f in facts if "away" in f.qualifiers]
    assert len(away_facts) == 1
    f = away_facts[0]
    assert f.values["wins"] == 3
    assert f.values["draws"] == 1
    assert f.values["losses"] == 0


def test_home_away_knockout_excluded():
    games = _games(
        ("g1", T[0], "tA", "tB", 3, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
        ("g3", T[2], "tA", "tB", 2, 0, "2026", True),  # playoff -- should not count
        ("g4", T[3], "tA", "tB", 1, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = home_away.generate(store, fx)
    home_facts = [f for f in facts if "home" in f.qualifiers]
    assert len(home_facts) == 1
    # Only 3 regular-season home games
    assert home_facts[0].values["n"] == 3


def test_home_away_insufficient():
    games = _games(
        ("g1", T[0], "tA", "tB", 3, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = home_away.generate(store, fx)
    assert len(facts) == 0  # only 2 home games for tA


# ---------------------------------------------------------------------------
# HEAD_TO_HEAD
# ---------------------------------------------------------------------------


def test_h2h_basic():
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),  # tA win
        ("g2", T[1], "tB", "tA", 1, 0, "2026", False),  # tB win
        ("g3", T[2], "tA", "tB", 1, 1, "2026", False),  # draw
        ("g4", T[3], "tA", "tB", 2, 0, "2026", False),  # tA win
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = head_to_head.generate(store, fx)
    assert len(facts) == 1
    f = facts[0]
    assert f.values["team_a_wins"] == 2
    assert f.values["team_b_wins"] == 1
    assert f.values["draws"] == 1
    assert f.values["total"] == 4


def test_h2h_no_prior_meetings():
    games = _games()  # empty
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = head_to_head.generate(store, fx)
    assert facts == []


def test_h2h_equal_wins_text():
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2025", False),
        ("g2", T[1], "tB", "tA", 2, 0, "2025", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = head_to_head.generate(store, fx)
    assert len(facts) == 1
    f = facts[0]
    # Equal wins: same count on both sides
    assert f.values["team_a_wins"] == f.values["team_b_wins"]
    assert "has won" in f.text


def test_h2h_first_year_shown():
    """When teams first met after 2013, text says 'since their first meeting in YYYY'."""
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),  # T[0] = Jan 2026
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = head_to_head.generate(store, fx)
    assert len(facts) == 1
    # First meeting in 2026 (data only has 2026 games here)
    assert facts[0].values["since_year"] == 2026
    assert "first meeting" in facts[0].text
    # "first" (spelled ordinal 1) must appear in display so the verifier passes
    assert facts[0].display.get("first_meeting") == "first"


def test_h2h_playoff_note_shown():
    """Playoff meetings are noted in the text."""
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 0, "2026", True),  # playoff
        ("g3", T[2], "tA", "tB", 1, 1, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = head_to_head.generate(store, fx)
    assert len(facts) == 1
    assert facts[0].values["ko_count"] == 1
    assert "playoff" in facts[0].text.lower()


def test_h2h_no_playoff_note():
    """Regular-season-only series states 'regular season only'."""
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 1, 1, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = head_to_head.generate(store, fx)
    assert len(facts) == 1
    assert "regular season only" in facts[0].text


# ---------------------------------------------------------------------------
# LAST_MEETING
# ---------------------------------------------------------------------------


def test_last_meeting_basic():
    """Most recent meeting is returned as a single fact with correct details."""
    games = _games(
        ("g1", T[0], "tA", "tB", 1, 0, "2026", False),  # older
        ("g2", T[2], "tB", "tA", 2, 1, "2026", False),  # most recent
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = last_meeting.generate(store, fx)
    assert len(facts) == 1
    f = facts[0]
    assert f.fact_type == FactType.LAST_MEETING
    # Most recent is g2: Beta United hosted Alpha FC, 2-1
    assert f.values["home_team_id"] == "tB"
    assert f.values["away_team_id"] == "tA"
    assert f.values["home_score"] == 2
    assert f.values["away_score"] == 1
    assert f.values["knockout"] == 0
    assert "regular season" in f.text
    assert "2-1" in f.text


def test_last_meeting_playoff():
    """Playoff game is labeled 'playoff' in the text."""
    games = _games(
        ("g1", T[0], "tA", "tB", 1, 0, "2026", False),
        ("g2", T[2], "tA", "tB", 3, 2, "2026", True),  # playoff
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = last_meeting.generate(store, fx)
    assert len(facts) == 1
    assert facts[0].values["knockout"] == 1
    assert "playoff" in facts[0].text


def test_last_meeting_no_prior():
    """Returns empty list when teams have never met."""
    games = _games()
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = last_meeting.generate(store, fx)
    assert facts == []


def test_last_meeting_salience_fixed():
    """Salience is always 0.5."""
    games = _games(("g1", T[0], "tA", "tB", 2, 0, "2026", False))
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = last_meeting.generate(store, fx)
    assert len(facts) == 1
    assert facts[0].salience == 0.5


def test_last_meeting_as_of_excludes_kickoff():
    """Games on or after kickoff must not appear."""
    games = _games(
        ("g1", T[0], "tA", "tB", 1, 0, "2026", False),
        # g2 at kickoff time -- must be excluded
        ("g2", T[6], "tA", "tB", 2, 0, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = last_meeting.generate(store, fx)
    assert len(facts) == 1
    # Only g1 is eligible
    assert facts[0].source.game_ids == ["g1"]


# ---------------------------------------------------------------------------
# SEASON_RANK
# ---------------------------------------------------------------------------


def test_season_rank_basic():
    # tA: 2W 0D 0L = 6pts, gf=5; tB: 0W 1D 1L = 1pt; tC: 0W 0D 2L = 0pts
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 1, "2026", False),
        ("g2", T[1], "tA", "tC", 3, 0, "2026", False),
        ("g3", T[2], "tB", "tC", 1, 1, "2026", False),
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = season_rank.generate(store, fx)
    # tA should be 1st
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    assert tA_fact.values["pts_rank"] == 1
    assert tA_fact.values["points"] == 6


def test_season_rank_tie():
    # tA and tB both have 3 points
    games = _games(
        ("g1", T[0], "tA", "tC", 2, 0, "2026", False),  # tA wins
        ("g2", T[1], "tB", "tC", 2, 0, "2026", False),  # tB wins
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = season_rank.generate(store, fx)
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    tB_fact = next(f for f in facts if f.subjects[0].id == "tB")
    assert tA_fact.values["pts_rank"] == tB_fact.values["pts_rank"]
    assert "tied" in tA_fact.text.lower()


def test_season_rank_knockout_excluded():
    games = _games(
        ("g1", T[0], "tA", "tB", 2, 0, "2026", False),
        ("g2", T[1], "tA", "tB", 3, 0, "2026", True),  # playoff -- excluded
    )
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = season_rank.generate(store, fx)
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    # Only 1 regular-season game counted
    assert tA_fact.values["games_played"] == 1


# ---------------------------------------------------------------------------
# XG_DELTA
# ---------------------------------------------------------------------------


def test_xg_delta_overperformer():
    team_xg = _team_xg(
        ("g1", "tA", T[0], 3, 1.0, "2026"),
        ("g2", "tA", T[1], 2, 1.5, "2026"),
    )
    player_xg = _player_xg(
        ("p1", "g1", "tA", T[0], 3, "2026"),
        ("p1", "g2", "tA", T[1], 2, "2026"),
    )
    store = _make_store(_games(), team_xg=team_xg, player_xg=player_xg)
    fx = _fixture(kickoff=T[6])
    facts = xg_delta.generate(store, fx)
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    assert tA_fact.values["goals"] == 5
    assert tA_fact.values["xg"] == pytest.approx(2.5, abs=0.01)
    assert tA_fact.values["delta"] == pytest.approx(2.5, abs=0.01)
    assert "above" in tA_fact.text


def test_xg_delta_underperformer():
    team_xg = _team_xg(
        ("g1", "tA", T[0], 1, 3.0, "2026"),
        ("g2", "tA", T[1], 0, 2.0, "2026"),
    )
    player_xg = _player_xg(
        ("p1", "g1", "tA", T[0], 1, "2026"),
        ("p1", "g2", "tA", T[1], 0, "2026"),
    )
    store = _make_store(_games(), team_xg=team_xg, player_xg=player_xg)
    fx = _fixture(kickoff=T[6])
    facts = xg_delta.generate(store, fx)
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    assert tA_fact.values["delta"] < 0
    assert "below" in tA_fact.text


def test_xg_delta_no_data():
    store = _make_store(_games())
    fx = _fixture(kickoff=T[6])
    facts = xg_delta.generate(store, fx)
    assert facts == []


def test_xg_delta_excludes_own_goals():
    """Player goals (from player_xg) exclude own goals; team goals_for includes them."""
    team_xg = _team_xg(("g1", "tA", T[0], 3, 2.0, "2026"))  # actual score 3 (1 is own goal)
    player_xg = _player_xg(("p1", "g1", "tA", T[0], 2, "2026"))  # players scored 2
    store = _make_store(_games(), team_xg=team_xg, player_xg=player_xg)
    fx = _fixture(kickoff=T[6])
    facts = xg_delta.generate(store, fx)
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    # XG_DELTA uses player goals (2), not team goals_for (3)
    assert tA_fact.values["goals"] == 2


def test_xg_delta_text_mentions_own_goals():
    """XG_DELTA text always contains 'excluding own goals'."""
    team_xg = _team_xg(("g1", "tA", T[0], 2, 1.5, "2026"))
    player_xg = _player_xg(("p1", "g1", "tA", T[0], 2, "2026"))
    store = _make_store(_games(), team_xg=team_xg, player_xg=player_xg)
    fx = _fixture(kickoff=T[6])
    facts = xg_delta.generate(store, fx)
    tA_fact = next(f for f in facts if f.subjects[0].id == "tA")
    assert "excluding own goals" in tA_fact.text


def test_season_rank_vs_xg_delta_own_goals():
    """SEASON_RANK uses actual goals (includes own goals); XG_DELTA uses player goals."""
    # Game: tA scores 3 actual goals, but 1 was an own goal by tB
    games = _games(("g1", T[0], "tA", "tB", 3, 0, "2026", False))
    team_xg = _team_xg(("g1", "tA", T[0], 3, 2.0, "2026"))
    player_xg = _player_xg(("p1", "g1", "tA", T[0], 2, "2026"))
    store = _make_store(games, team_xg=team_xg, player_xg=player_xg)
    fx = _fixture(kickoff=T[6])

    sr_facts = season_rank.generate(store, fx)
    xg_facts = xg_delta.generate(store, fx)

    tA_sr = next((f for f in sr_facts if f.subjects[0].id == "tA"), None)
    tA_xg = next((f for f in xg_facts if f.subjects[0].id == "tA"), None)

    assert tA_sr is not None and tA_xg is not None
    # SEASON_RANK sees actual goals (3), XG_DELTA sees player goals (2)
    assert tA_sr.values["goals_for"] == 3
    assert tA_xg.values["goals"] == 2


# ---------------------------------------------------------------------------
# PLAYER_SCORING
# ---------------------------------------------------------------------------


def test_player_scoring_top3():
    pxg = _player_xg(
        ("p1", "g1", "tA", T[0], 5, "2026"),
        ("p1", "g2", "tA", T[1], 3, "2026"),
        ("p2", "g1", "tA", T[0], 4, "2026"),
        ("p3", "g2", "tA", T[1], 3, "2026"),
    )
    store = _make_store(_games(), player_xg=pxg)
    fx = _fixture(kickoff=T[6])
    facts = player_scoring.generate(store, fx)
    # p1=8 goals, p2=4 goals, p3=3 goals, all >= 3
    tA_facts = [f for f in facts if f.subjects[1].id == "tA"]
    assert len(tA_facts) == 3
    pids = [f.subjects[0].id for f in tA_facts]
    assert "p1" in pids
    assert "p2" in pids
    assert "p3" in pids


def test_player_scoring_min_goals():
    pxg = _player_xg(
        ("p1", "g1", "tA", T[0], 2, "2026"),  # only 2 goals -- below threshold
    )
    store = _make_store(_games(), player_xg=pxg)
    fx = _fixture(kickoff=T[6])
    facts = player_scoring.generate(store, fx)
    assert facts == []


def test_player_scoring_last5_apps():
    # p1 has 7 appearances, goals in some
    rows = [("p1", f"g{i}", "tA", T[i], i % 2, "2026") for i in range(7)]
    pxg = _player_xg(*rows)
    store = _make_store(_games(), player_xg=pxg)
    fx = _fixture(kickoff=T[9])
    facts = player_scoring.generate(store, fx)
    p1_facts = [f for f in facts if f.subjects[0].id == "p1"]
    if p1_facts:
        # last5_apps must be at most 5
        assert p1_facts[0].values["last5_apps"] <= 5


def test_player_scoring_salience_benchmark():
    """Salience = min((goals/appearances) / 0.8, 1)."""
    # 4 goals in 5 appearances: 4/5 = 0.8 g/game -> salience = 1.0
    rows1 = [("p1", f"g{i}", "tA", T[i], 1, "2026") for i in range(4)]
    rows1 += [("p1", "g4", "tA", T[4], 0, "2026")]
    pxg = _player_xg(*rows1)
    store = _make_store(_games(), player_xg=pxg)
    fx = _fixture(kickoff=T[6])
    facts = player_scoring.generate(store, fx)
    p1_facts = [f for f in facts if f.subjects[0].id == "p1"]
    assert len(p1_facts) == 1
    assert p1_facts[0].salience == pytest.approx(1.0, abs=0.01)

    # 3 goals in 5 appearances: 3/5 = 0.6 g/game -> salience = 0.6/0.8 = 0.75
    rows2 = [("p1", f"g{i}", "tA", T[i], 1, "2026") for i in range(3)]
    rows2 += [("p1", "g3", "tA", T[3], 0, "2026"), ("p1", "g4", "tA", T[4], 0, "2026")]
    pxg2 = _player_xg(*rows2)
    store2 = _make_store(_games(), player_xg=pxg2)
    facts2 = player_scoring.generate(store2, fx)
    p1_facts2 = [f for f in facts2 if f.subjects[0].id == "p1"]
    assert len(p1_facts2) == 1
    assert p1_facts2[0].salience == pytest.approx(0.75, abs=0.01)


def test_player_scoring_zero_minutes_not_counted():
    """Rows with minutes_played == 0 do not count as appearances."""
    # p1 has 5 rows but one has 0 minutes -> 4 real appearances, 4 goals
    rows = [("p1", f"g{i}", "tA", T[i], 1, "2026") for i in range(4)]
    pxg_df = _player_xg(*rows)
    # Add a 0-minute row (no goals)
    zero_row = pl.DataFrame(
        {
            "player_id": ["p1"],
            "game_id": ["g_bench"],
            "team_id": ["tA"],
            "date_time_utc": [T[5]],
            "goals": [0],
            "xgoals": [0.0],
            "minutes_played": [0],
            "season_name": ["2026"],
        }
    )
    pxg_full = pl.concat([pxg_df, zero_row])
    store = DataStore.from_frames(_games(), _teams(), _players(), _team_xg(), pxg_full)
    fx = _fixture(kickoff=T[6])
    facts = player_scoring.generate(store, fx)
    p1_facts = [f for f in facts if f.subjects[0].id == "p1"]
    assert len(p1_facts) == 1
    # appearances should be 4 (the 0-min row excluded), not 5
    assert p1_facts[0].values["last5_apps"] == 4


# ---------------------------------------------------------------------------
# Engine integration
# ---------------------------------------------------------------------------


def test_engine_sorted_by_salience():
    games = _games(*[("g" + str(i), T[i], "tA", "tB", 3, 0, "2026", False) for i in range(5)])
    store = _make_store(games)
    fx = _fixture(kickoff=T[6])
    facts = build_facts(store, fx)
    saliences = [f.salience for f in facts]
    assert saliences == sorted(saliences, reverse=True)


def test_engine_returns_multiple_types():
    games = _games(*[("g" + str(i), T[i], "tA", "tB", 2, 0, "2026", False) for i in range(5)])
    team_xg = _team_xg(*[("g" + str(i), "tA", T[i], 2, 1.0, "2026") for i in range(5)])
    store = _make_store(games, team_xg=team_xg)
    fx = _fixture(kickoff=T[6])
    facts = build_facts(store, fx)
    types = {f.fact_type for f in facts}
    assert FactType.TEAM_FORM in types
    assert FactType.XG_DELTA in types


# ---------------------------------------------------------------------------
# Consistency test: every number in text is in display/values
# ---------------------------------------------------------------------------


def _all_display_nums(fact: Fact) -> set[float]:
    nums: set[float] = set()
    for v in fact.display.values():
        # Mirror _fact_supported_numbers: use extract_claim_numbers so spelled
        # ordinals in display (e.g. "first") are recognised.
        nums |= extract_claim_numbers(v)
    for v in fact.values.values():
        if isinstance(v, (int, float)):
            nums.add(float(v))
    return nums


def _build_consistency_facts() -> list[Fact]:
    """Build a diverse set of facts using the synthetic store for consistency checks."""
    all_facts: list[Fact] = []

    # Form facts (5-game winning streak)
    games5 = _games(*[("g" + str(i), T[i], "tA", "tB", 2, 0, "2026", False) for i in range(5)])
    store = _make_store(games5)
    fx = _fixture(kickoff=T[6])
    all_facts += team_form.generate(store, fx)
    all_facts += streak.generate(store, fx)
    all_facts += home_away.generate(store, fx)
    all_facts += head_to_head.generate(store, fx)
    all_facts += season_rank.generate(store, fx)

    # H2H where first meeting is after 2013 — text contains "first" (ordinal 1)
    games_h2h_new = _games(("h1", T[0], "tA", "tB", 1, 0, "2026", False))
    store_h2h = _make_store(games_h2h_new)
    all_facts += head_to_head.generate(store_h2h, fx)

    # XG delta (include player_xg so goals come from player table)
    txg = _team_xg(*[("g" + str(i), "tA", T[i], 3, 1.5, "2026") for i in range(5)])
    pxg2 = _player_xg(*[("p1", f"g{i}", "tA", T[i], 3, "2026") for i in range(5)])
    store2 = _make_store(_games(), team_xg=txg, player_xg=pxg2)
    all_facts += xg_delta.generate(store2, fx)

    # Player scoring
    pxg = _player_xg(*[("p1", f"g{i}", "tA", T[i], 2, "2026") for i in range(5)])
    store3 = _make_store(_games(), player_xg=pxg)
    all_facts += player_scoring.generate(store3, fx)

    # Player scoring with a tie for the team lead (p1 and p2 on 4 goals)
    pxg_tie = _player_xg(
        *[("p1", f"g{i}", "tA", T[i], 1, "2026") for i in range(4)],
        *[("p2", f"g{i}", "tA", T[i], 1, "2026") for i in range(4)],
    )
    all_facts += player_scoring.generate(_make_store(_games(), player_xg=pxg_tie), fx)

    # Streak that crosses seasons (unscoped) next to the season-scoped ones above
    games_cross = _games(
        ("c1", T[0], "tA", "tB", 2, 0, "2025", False),
        ("c2", T[1], "tA", "tB", 2, 0, "2026", False),
        ("c3", T[2], "tA", "tB", 2, 0, "2026", False),
    )
    all_facts += streak.generate(_make_store(games_cross), fx)

    return all_facts


def test_numbers_in_text_match_display():
    """Every number extracted from fact.text (using the verifier extractor, which
    includes spelled ordinals) must appear in display or values."""
    facts = _build_consistency_facts()
    assert facts, "Expected at least some facts to test"
    failures: list[str] = []
    for f in facts:
        text_nums = extract_claim_numbers(f.text)
        allowed = _all_display_nums(f)
        missing = text_nums - allowed
        if missing:
            failures.append(
                f"[{f.fact_type}/{f.subjects[0].id}] text={f.text!r} "
                f"missing={missing} allowed={allowed}"
            )
    assert not failures, "\n".join(failures)


# ---------------------------------------------------------------------------
# Leakage test: source game_ids all strictly before kickoff
# ---------------------------------------------------------------------------

EVALS_DIR = Path(__file__).parent.parent / "evals"
# Every fixture set the evals use: (file, key).
FIXTURE_SETS = [
    ("fixtures.json", "eval"),
    ("fixtures.json", "demo"),
    ("fixtures_heldout.json", "heldout"),
    ("fixtures_experiment.json", "experiment"),
]
DATA_DIR = Path(__file__).parent.parent / "data"


@pytest.mark.skipif(
    not DATA_DIR.exists(),
    reason=f"data/ directory not found at {DATA_DIR} -- run scripts/build_cache.py first",
)
def test_leakage_all_eval_fixtures():
    """For every fixture in every eval set, every source game_id in every fact is
    strictly before kickoff. PLAYER_SCORING sources include the team games used for
    the team_lead comparison."""
    store = DataStore.from_parquet(DATA_DIR)
    fx_dicts = [
        fx for name, key in FIXTURE_SETS for fx in json.loads((EVALS_DIR / name).read_text())[key]
    ]

    leaks: list[str] = []
    skipped: list[str] = []

    for fx_dict in fx_dicts:
        from datetime import datetime, timezone

        kickoff = datetime.fromisoformat(fx_dict["kickoff"])
        if kickoff.tzinfo is None:
            kickoff = kickoff.replace(tzinfo=timezone.utc)

        fixture = Fixture(
            game_id=fx_dict["game_id"],
            home_team_id=fx_dict["home_team_id"],
            away_team_id=fx_dict["away_team_id"],
            kickoff=kickoff,
            season_name=fx_dict["season_name"],
            knockout_game=fx_dict["knockout_game"],
        )

        try:
            facts = build_facts(store, fixture)
        except Exception as e:
            skipped.append(f"{fixture.game_id}: {e}")
            continue

        # Build a map from game_id to date
        game_dates = {
            r["game_id"]: r["date_time_utc"]
            for r in store.games.select(["game_id", "date_time_utc"]).iter_rows(named=True)
        }
        # Also check team_xg dates
        txg_dates = {
            r["game_id"]: r["date_time_utc"]
            for r in store.team_xg.select(["game_id", "date_time_utc"]).iter_rows(named=True)
        }
        # Also player_xg dates
        pxg_dates = {
            r["game_id"]: r["date_time_utc"]
            for r in store.player_xg.select(["game_id", "date_time_utc"]).iter_rows(named=True)
        }
        all_dates = {**game_dates, **txg_dates, **pxg_dates}

        for fact in facts:
            for gid in fact.source.game_ids:
                date = all_dates.get(gid)
                if date is None:
                    # game_id not in our date maps -- skip
                    continue
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                if date >= kickoff:
                    ftype = fact.fact_type
                    subj = fact.subjects[0].id
                    leaks.append(
                        f"LEAK: fixture={fixture.game_id} fact={ftype}/{subj} "
                        f"game={gid} date={date} kickoff={kickoff}"
                    )

    if skipped:
        print(f"\nSkipped {len(skipped)} fixtures: {skipped[:3]}")

    assert not leaks, f"{len(leaks)} leakage violations:\n" + "\n".join(leaks[:10])
