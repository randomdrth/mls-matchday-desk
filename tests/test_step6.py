"""Step 6 tests: verifier, taxonomy, number extractor extensions.

Unit tests: one passing and one failing example per error type.
Regression tests: real claims from runs e3a26e62 (large) and e8c8a1b6 (small),
loaded from tests/fixtures/real_claims.json.

NAME check is skipped in regression tests (store=None) because the parquet
cache is gitignored; it is exercised separately in unit tests with a minimal
synthetic store.
"""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from matchday.verify.extract import extract_claim_numbers, extract_dates, extract_numbers
from matchday.verify.taxonomy import ErrorType, VerifyStatus
from matchday.verify.verifier import verify_claims

FIXTURES = Path(__file__).parent / "fixtures" / "real_claims.json"

# ---------------------------------------------------------------------------
# Helpers: minimal synthetic data for unit tests
# ---------------------------------------------------------------------------

_FIXTURE = {
    "game_id": "fx1",
    "home_team_id": "tA",
    "away_team_id": "tB",
    "kickoff": "2026-05-01T20:00:00Z",
    "season_name": "2026",
    "knockout_game": False,
}

_FACT_A = {
    "fact_id": "fx1:TEAM_FORM:tA:aabbccdd",
    "fixture_id": "fx1",
    "fact_type": "TEAM_FORM",
    "text": "Alpha FC has gone 4 wins, 0 draws, 1 loss with 11 goals in their last 5 matches.",
    "values": {"wins": 4, "draws": 0, "losses": 1, "goals_for": 11, "n": 5},
    "display": {"wins": "4", "draws": "0", "losses": "1", "goals_for": "11", "n": "5"},
    "qualifiers": ["last 5"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.8,
}

_FACT_B = {
    "fact_id": "fx1:HEAD_TO_HEAD:tA:tB:11223344",
    "fixture_id": "fx1",
    "fact_type": "HEAD_TO_HEAD",
    "text": "Alpha FC leads the head-to-head series against Beta United.",
    "values": {"team_a_wins": 3, "team_b_wins": 1, "draws": 2, "total": 6},
    "display": {"team_a_wins": "3", "team_b_wins": "1", "draws": "2", "total": "6"},
    "qualifiers": ["since 2013"],
    "subjects": [
        {"kind": "team", "id": "tA", "name": "Alpha FC"},
        {"kind": "team", "id": "tB", "name": "Beta United"},
    ],
    "salience": 0.6,
}

# A fact whose only subject is a third team (not a fixture team)
_FACT_IRRELEVANT = {
    "fact_id": "fx1:TEAM_FORM:tC:cccccccc",
    "fixture_id": "fx1",
    "fact_type": "TEAM_FORM",
    "text": "Gamma Rangers had a good run.",
    "values": {"wins": 5},
    "display": {"wins": "5"},
    "qualifiers": ["last 5"],
    "subjects": [{"kind": "team", "id": "tC", "name": "Gamma Rangers"}],
    "salience": 0.5,
}

# SEASON_RANK fact with "tied" in display — for CONTEXT tests
_FACT_TIED = {
    "fact_id": "fx1:SEASON_RANK:tA:tieddddd",
    "fixture_id": "fx1",
    "fact_type": "SEASON_RANK",
    "text": "Alpha FC is tied for 1st in MLS with 21 points.",
    "values": {"pts_rank": 1, "points": 21, "games_played": 8, "n_teams": 30},
    "display": {"rank": "tied for 1st", "points": "21", "games_played": "8"},
    "qualifiers": ["2026 season", "regular season", "MLS"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.9,
}

# PLAYER_SCORING fact — for NAME tests
_FACT_PLAYER = {
    "fact_id": "fx1:PLAYER_SCORING:pA:12345678",
    "fixture_id": "fx1",
    "fact_type": "PLAYER_SCORING",
    "text": "Carlos Vela has scored 5 goals for Alpha FC this season.",
    "values": {"season_goals": 5, "last5_goals": 2, "last5_apps": 5},
    "display": {"season_goals": "5", "last5_goals": "2", "last5_apps": "5"},
    "qualifiers": ["2026 season"],
    "subjects": [
        {"kind": "player", "id": "pA", "name": "Carlos Vela"},
        {"kind": "team", "id": "tA", "name": "Alpha FC"},
    ],
    "salience": 0.7,
}

_ALL_FACTS = [_FACT_A, _FACT_B, _FACT_IRRELEVANT, _FACT_TIED, _FACT_PLAYER]


def _make_store():
    """Minimal DataStore with two fixture teams, one third team, and one player."""
    from datetime import datetime, timezone

    from matchday.data.store import DataStore

    UTC = timezone.utc
    games = pl.DataFrame(
        {
            "game_id": ["fx1"],
            "date_time_utc": [datetime(2026, 5, 1, 20, 0, tzinfo=UTC)],
            "home_team_id": ["tA"],
            "away_team_id": ["tB"],
            "home_score": [0],
            "away_score": [0],
            "season_name": ["2026"],
            "knockout_game": [False],
            "status": ["FullTime"],
        }
    )
    teams = pl.DataFrame(
        {
            "team_id": ["tA", "tB", "tC"],
            "team_name": ["Alpha FC", "Beta United", "Gamma Rangers"],
            "team_short_name": ["Alpha", "Beta", "Gamma"],
            "team_abbreviation": ["ALP", "BET", "GAM"],
            "competition": ["mls", "mls", "mls"],
        }
    )
    players = pl.DataFrame(
        {
            "player_id": ["pA"],
            "player_name": ["Carlos Vela"],
        }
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
        teams,
        players,
        pl.DataFrame({c: [] for c in team_xg_cols}),
        pl.DataFrame({c: [] for c in player_xg_cols}),
    )


def _claim(cid, text, fact_ids, section="form"):
    return {"claim_id": cid, "section": section, "text": text, "fact_ids": fact_ids}


# ===========================================================================
# extract_numbers extension tests
# ===========================================================================


def test_extract_ordinal_first():
    # extract_claim_numbers includes spelled ordinals; extract_numbers does not
    assert 1.0 in extract_claim_numbers("tied for first in MLS")
    assert 1.0 not in extract_numbers("tied for first in MLS")


def test_extract_ordinal_twentieth():
    assert 20.0 in extract_claim_numbers("finishing twentieth this season")


def test_extract_dates_found():
    dates = extract_dates("last met on October 18, 2025 in San Jose")
    assert len(dates) == 1
    assert "October 18, 2025" in dates[0]


def test_extract_dates_none():
    assert extract_dates("no date here") == []


# ===========================================================================
# UNSUPPORTED
# ===========================================================================


def test_unsupported_pass():
    """Claim with citations is not UNSUPPORTED."""
    results = verify_claims(
        [_claim("c1", "Alpha FC is in good form.", ["fx1:TEAM_FORM:tA:aabbccdd"])],
        _ALL_FACTS,
        _FIXTURE,
    )
    assert results[0].status != VerifyStatus.UNSUPPORTED


def test_unsupported_fail():
    """Claim with no citations is UNSUPPORTED."""
    results = verify_claims(
        [_claim("c1", "Alpha FC is in good form.", [])],
        _ALL_FACTS,
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.UNSUPPORTED
    assert ErrorType.UNSUPPORTED in r.error_types


# ===========================================================================
# CITATION
# ===========================================================================


def test_citation_pass():
    """Known fact_id does not trigger CITATION."""
    results = verify_claims(
        [_claim("c1", "Alpha FC won 4 times.", ["fx1:TEAM_FORM:tA:aabbccdd"])],
        _ALL_FACTS,
        _FIXTURE,
    )
    assert ErrorType.CITATION not in results[0].error_types


def test_citation_fail():
    """Unknown fact_id triggers CITATION error."""
    results = verify_claims(
        [_claim("c1", "Alpha FC won 4 times.", ["fx1:NONEXISTENT:tA:00000000"])],
        _ALL_FACTS,
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CITATION in r.error_types


# ===========================================================================
# RETRIEVAL_IRRELEVANT
# ===========================================================================


def test_retrieval_irrelevant_pass():
    """Fact whose subject is a fixture team is relevant."""
    results = verify_claims(
        [_claim("c1", "Alpha FC won 4.", ["fx1:TEAM_FORM:tA:aabbccdd"])],
        _ALL_FACTS,
        _FIXTURE,
    )
    assert ErrorType.RETRIEVAL_IRRELEVANT not in results[0].error_types


def test_retrieval_irrelevant_fail():
    """Fact whose only subject is a non-fixture team is irrelevant."""
    results = verify_claims(
        [_claim("c1", "Gamma Rangers had a good run.", ["fx1:TEAM_FORM:tC:cccccccc"])],
        _ALL_FACTS,
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.RETRIEVAL_IRRELEVANT in r.error_types


# ===========================================================================
# NUMBER
# ===========================================================================


def test_number_pass():
    """Numbers in claim all match cited fact values."""
    results = verify_claims(
        [_claim("c1", "Alpha FC won 4 of their last 5 matches.", ["fx1:TEAM_FORM:tA:aabbccdd"])],
        _ALL_FACTS,
        _FIXTURE,
    )
    assert ErrorType.NUMBER not in results[0].error_types


def test_number_fail():
    """A number in the claim that is not in cited fact values triggers NUMBER."""
    # Claim says 7 goals but fact has 11 goals
    results = verify_claims(
        [_claim("c1", "Alpha FC scored 7 goals in their last 5.", [_FACT_A["fact_id"]])],
        _ALL_FACTS,
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.NUMBER in r.error_types


def test_number_zero_pass():
    """'zero' (spelled number) matches 0 in fact values."""
    results = verify_claims(
        [_claim("c1", "Alpha FC had zero draws in their last 5.", ["fx1:TEAM_FORM:tA:aabbccdd"])],
        _ALL_FACTS,
        _FIXTURE,
    )
    assert ErrorType.NUMBER not in results[0].error_types


def test_number_date_string_pass():
    """Date string compared as whole date against fact display; no false NUMBER fail."""
    fact_with_date = {
        "fact_id": "fx1:LAST_MEETING:tA:tB:datefact",
        "fixture_id": "fx1",
        "fact_type": "LAST_MEETING",
        "text": "Last met on October 18, 2025.",
        "values": {"date_str": "October 18, 2025", "home_score": 2, "away_score": 1, "knockout": 0},
        "display": {"date_str": "October 18, 2025", "score": "2-1"},
        "qualifiers": ["regular season"],
        "subjects": [
            {"kind": "team", "id": "tA", "name": "Alpha FC"},
            {"kind": "team", "id": "tB", "name": "Beta United"},
        ],
        "salience": 0.5,
    }
    fid = fact_with_date["fact_id"]
    results = verify_claims(
        [_claim("c1", "Teams last met on October 18, 2025 when Alpha FC won 2-1.", [fid])],
        [fact_with_date],
        _FIXTURE,
    )
    assert ErrorType.NUMBER not in results[0].error_types


# ===========================================================================
# NAME
# ===========================================================================


def test_name_pass():
    """Names in claim are fixture teams — NAME check passes."""
    store = _make_store()
    results = verify_claims(
        [_claim("c1", "Alpha FC leads the series against Beta United.", [_FACT_B["fact_id"]])],
        _ALL_FACTS,
        _FIXTURE,
        store=store,
    )
    assert ErrorType.NAME not in results[0].error_types


def test_name_fail():
    """A team name in claim is not a fixture team and not in cited fact subjects."""
    store = _make_store()
    # Claim mentions Gamma Rangers (tC) but only cites a fact about Alpha FC (tA)
    results = verify_claims(
        [_claim("c1", "Gamma Rangers will face Alpha FC tonight.", ["fx1:TEAM_FORM:tA:aabbccdd"])],
        _ALL_FACTS,
        _FIXTURE,
        store=store,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.NAME in r.error_types


# ===========================================================================
# CONTEXT
# ===========================================================================


def test_context_all_time_fail():
    """'all-time' in claim always fails CONTEXT."""
    results = verify_claims(
        [_claim("c1", "Alpha FC leads the all-time series 3-1.", [_FACT_B["fact_id"]])],
        _ALL_FACTS,
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CONTEXT in r.error_types


def test_context_sole_position_with_tied_fact_fail():
    """'MLS leaders' fails CONTEXT when cited fact display contains 'tied'."""
    results = verify_claims(
        [_claim("c1", "Alpha FC are the MLS leaders with 21 points.", [_FACT_TIED["fact_id"]])],
        _ALL_FACTS,
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CONTEXT in r.error_types


def test_context_tied_for_first_pass():
    """'tied for first' is not a sole-position phrase — CONTEXT passes."""
    tid = _FACT_TIED["fact_id"]
    results = verify_claims(
        [_claim("c1", "Alpha FC sit tied for first in MLS with 21 points.", [tid])],
        _ALL_FACTS,
        _FIXTURE,
    )
    assert ErrorType.CONTEXT not in results[0].error_types


# ===========================================================================
# CONTEXT — qualifier group: location {home, away, road}
# ===========================================================================

_FACT_HOME = {
    "fact_id": "fx1:HOME_AWAY_RECORD:tA:homexxxx",
    "fixture_id": "fx1",
    "fact_type": "HOME_AWAY_RECORD",
    "text": "Alpha FC is 5 wins, 1 draw, 1 loss at home.",
    "values": {"wins": 5, "draws": 1, "losses": 1, "goals_for": 12, "goals_against": 5, "n": 7},
    "display": {"wins": "5", "draws": "1", "losses": "1", "n": "7"},
    "qualifiers": ["home", "2026 season", "regular season"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.7,
}

_FACT_AWAY = {
    "fact_id": "fx1:HOME_AWAY_RECORD:tB:awayxxxx",
    "fixture_id": "fx1",
    "fact_type": "HOME_AWAY_RECORD",
    "text": "Beta United is 2 wins, 2 draws, 3 losses away.",
    "values": {"wins": 2, "draws": 2, "losses": 3, "goals_for": 7, "goals_against": 10, "n": 7},
    "display": {"wins": "2", "draws": "2", "losses": "3", "n": "7"},
    "qualifiers": ["away", "2026 season", "regular season"],
    "subjects": [{"kind": "team", "id": "tB", "name": "Beta United"}],
    "salience": 0.5,
}


def test_context_location_home_matches_home_fact_pass():
    """Claim says 'home'; cited fact has 'home' qualifier — no CONTEXT error."""
    results = verify_claims(
        [_claim("c1", "Alpha FC is 5-1-1 at home this season.", [_FACT_HOME["fact_id"]])],
        [_FACT_HOME, _FACT_AWAY],
        _FIXTURE,
    )
    assert ErrorType.CONTEXT not in results[0].error_types


def test_context_location_home_cites_away_fact_fail():
    """Claim says 'home'; cited fact has ONLY 'away' qualifier — CONTEXT error."""
    results = verify_claims(
        [_claim("c1", "Alpha FC is 2-2-3 at home this season.", [_FACT_AWAY["fact_id"]])],
        [_FACT_HOME, _FACT_AWAY],
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CONTEXT in r.error_types


# ===========================================================================
# CONTEXT — qualifier group: window {last N, season, since YEAR}
# ===========================================================================


def test_context_window_this_season_matches_season_fact_pass():
    """Claim says 'this season'; cited fact has season qualifier — no CONTEXT error."""
    results = verify_claims(
        [_claim("c1", "Alpha FC has 21 points this season.", [_FACT_TIED["fact_id"]])],
        _ALL_FACTS,
        _FIXTURE,
    )
    assert ErrorType.CONTEXT not in results[0].error_types


def test_context_window_this_season_cites_last5_fact_fail():
    """Claim says 'this season'; ALL cited facts have ONLY 'last 5' qualifier — CONTEXT error."""
    results = verify_claims(
        [_claim("c1", "Alpha FC has 4 wins this season.", [_FACT_A["fact_id"]])],
        _ALL_FACTS,
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CONTEXT in r.error_types


# ===========================================================================
# CONTEXT — qualifier group: outcome {unbeaten, winless}
# ===========================================================================

_FACT_UNBEATEN = {
    "fact_id": "fx1:STREAK:tA:unbeatxx",
    "fixture_id": "fx1",
    "fact_type": "STREAK",
    "text": "Alpha FC is on a 5-match unbeaten run.",
    "values": {"streak_length": 5},
    "display": {"streak_length": "5"},
    "qualifiers": ["unbeaten run"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.75,
}

_FACT_WINLESS = {
    "fact_id": "fx1:STREAK:tB:winlesxx",
    "fixture_id": "fx1",
    "fact_type": "STREAK",
    "text": "Beta United is on a 4-match winless run.",
    "values": {"streak_length": 4},
    "display": {"streak_length": "4"},
    "qualifiers": ["winless run"],
    "subjects": [{"kind": "team", "id": "tB", "name": "Beta United"}],
    "salience": 0.65,
}


def test_context_outcome_unbeaten_matches_unbeaten_fact_pass():
    """Claim says 'unbeaten'; cited fact has 'unbeaten run' qualifier — no CONTEXT error."""
    results = verify_claims(
        [_claim("c1", "Alpha FC has gone unbeaten in 5 matches.", [_FACT_UNBEATEN["fact_id"]])],
        [_FACT_UNBEATEN, _FACT_WINLESS],
        _FIXTURE,
    )
    assert ErrorType.CONTEXT not in results[0].error_types


def test_context_outcome_unbeaten_cites_winless_fact_fail():
    """Claim says 'unbeaten'; cited fact has 'winless run' qualifier — CONTEXT error."""
    results = verify_claims(
        [_claim("c1", "Beta United has gone unbeaten in 4 matches.", [_FACT_WINLESS["fact_id"]])],
        [_FACT_UNBEATEN, _FACT_WINLESS],
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CONTEXT in r.error_types


# ===========================================================================
# CONTEXT — qualifier group: direction {scored, conceded}
# ===========================================================================

_FACT_SCORED = {
    "fact_id": "fx1:CUSTOM:tA:scoredxx",
    "fixture_id": "fx1",
    "fact_type": "SEASON_RANK",
    "text": "Alpha FC has scored 20 goals.",
    "values": {"n": 20},
    "display": {"n": "20"},
    "qualifiers": ["scored"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.5,
}

_FACT_CONCEDED = {
    "fact_id": "fx1:CUSTOM:tA:concedxx",
    "fixture_id": "fx1",
    "fact_type": "SEASON_RANK",
    "text": "Alpha FC has conceded 10 goals.",
    "values": {"n": 10},
    "display": {"n": "10"},
    "qualifiers": ["conceded"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.5,
}


def test_context_direction_scored_matches_scored_fact_pass():
    """Claim says 'scored'; cited fact has 'scored' qualifier — no CONTEXT error."""
    results = verify_claims(
        [_claim("c1", "Alpha FC has scored 20 goals.", [_FACT_SCORED["fact_id"]])],
        [_FACT_SCORED, _FACT_CONCEDED],
        _FIXTURE,
    )
    assert ErrorType.CONTEXT not in results[0].error_types


def test_context_direction_scored_cites_conceded_fact_fail():
    """Claim says 'scored' (only); cited fact has 'conceded' (not 'scored') qualifier — CONTEXT error."""  # noqa: E501
    results = verify_claims(
        [_claim("c1", "Alpha FC has scored 10 goals.", [_FACT_CONCEDED["fact_id"]])],
        [_FACT_SCORED, _FACT_CONCEDED],
        _FIXTURE,
    )
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CONTEXT in r.error_types


# ===========================================================================
# Regression tests from real runs
# ===========================================================================


@pytest.fixture(scope="module")
def real_data():
    return json.loads(FIXTURES.read_text())


def _get_facts_for_claim(facts_list: list[dict], claim: dict) -> list[dict]:
    facts_by_id = {f["fact_id"]: f for f in facts_list}
    return [facts_by_id[fid] for fid in claim["fact_ids"] if fid in facts_by_id]


def test_regression_large_C1_context_mls_leaders(real_data):
    """Large model C1: 'MLS leaders' fails CONTEXT (cited fact is 'tied for 1st')."""
    run = real_data["runs"]["e3a26e62-9bdf-4311-974e-b35be571b737"]
    claim = next(c for c in run["claims"] if c["claim_id"] == "C1")
    results = verify_claims([claim], real_data["facts"], real_data["fixture"])
    r = results[0]
    assert r.status == VerifyStatus.FAILED, f"Expected FAILED, got {r.status}: {r.reason}"
    assert ErrorType.CONTEXT in r.error_types


def test_regression_large_C6_context_all_time(real_data):
    """Large model C6: 'all-time regular-season series' fails CONTEXT."""
    run = real_data["runs"]["e3a26e62-9bdf-4311-974e-b35be571b737"]
    claim = next(c for c in run["claims"] if c["claim_id"] == "C6")
    results = verify_claims([claim], real_data["facts"], real_data["fixture"])
    r = results[0]
    assert r.status == VerifyStatus.FAILED, f"Expected FAILED, got {r.status}: {r.reason}"
    assert ErrorType.CONTEXT in r.error_types


def test_regression_small_C1_number_kickoff(real_data):
    """Small model C1: kickoff date/time citing SEASON_RANK fails NUMBER."""
    run = real_data["runs"]["e8c8a1b6-3a8f-4cf7-a69b-9643f84e3654"]
    claim = next(c for c in run["claims"] if c["claim_id"] == "C1")
    results = verify_claims([claim], real_data["facts"], real_data["fixture"])
    r = results[0]
    assert r.status == VerifyStatus.FAILED, f"Expected FAILED, got {r.status}: {r.reason}"
    assert ErrorType.NUMBER in r.error_types


def test_regression_small_C2_tied_for_first_verified(real_data):
    """Small model C2: 'tied for first' with 21 points verifies."""
    run = real_data["runs"]["e8c8a1b6-3a8f-4cf7-a69b-9643f84e3654"]
    claim = next(c for c in run["claims"] if c["claim_id"] == "C2")
    results = verify_claims([claim], real_data["facts"], real_data["fixture"])
    r = results[0]
    assert r.status == VerifyStatus.VERIFIED, f"Expected VERIFIED, got {r.status}: {r.reason}"


def test_regression_small_C4_zero_wins_verified(real_data):
    """Small model C4: 'zero wins, three draws, two losses' verifies."""
    run = real_data["runs"]["e8c8a1b6-3a8f-4cf7-a69b-9643f84e3654"]
    claim = next(c for c in run["claims"] if c["claim_id"] == "C4")
    results = verify_claims([claim], real_data["facts"], real_data["fixture"])
    r = results[0]
    assert r.status == VerifyStatus.VERIFIED, f"Expected VERIFIED, got {r.status}: {r.reason}"
