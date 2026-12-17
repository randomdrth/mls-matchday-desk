"""Verifier v2 regression tests.

Each test is derived from a real false-positive in evals/results/review_flagged_v1.csv.
Root causes fixed:
  Fix 1 — name lexicon: remove "united" alias; deduplicate ambiguous short names;
           longest-match greedy scan.
  Fix 2 — season year in display: season-scoped facts now carry season_year in display.
  Fix 3 — nominal number patterns: "two sides/teams", "first N" are not quantities.
  Fix 4 — CONTEXT subject-scoping: "last 5 ... this season" window, outcome group.
  Fix 5 — RunRecord carries retrieved_facts.
  Fix 6 — mutation pool filters dirty=False and matches git_sha.
"""

from __future__ import annotations

import polars as pl
import pytest

from matchday.tracking.runlog import RunRecord
from matchday.verify.extract import extract_claim_numbers
from matchday.verify.taxonomy import ErrorType, VerifyStatus
from matchday.verify.verifier import verify_claims

# ---------------------------------------------------------------------------
# Shared synthetic fixtures
# ---------------------------------------------------------------------------

_FIXTURE_DCU = {
    "game_id": "2lqROePJQr",
    "home_team_id": "tDCU",
    "away_team_id": "tSTL",
    "kickoff": "2026-05-16T23:30:00Z",
    "season_name": "2026",
    "knockout_game": False,
}

_FIXTURE_NYCFC = {
    "game_id": "N6MmgzGWqE",
    "home_team_id": "tTFC",
    "away_team_id": "tNYC",
    "kickoff": "2026-08-29T23:30:00Z",
    "season_name": "2026",
    "knockout_game": False,
}

_FIXTURE_MNU = {
    "game_id": "7VqGXPWdQv",
    "home_team_id": "tMNU",
    "away_team_id": "tSKC",
    "kickoff": "2026-10-28T00:30:00Z",
    "season_name": "2026",
    "knockout_game": False,
}

# --- Fact helpers ---


def _team_form_fact(fixture_id, team_id, team_name, wins=4, draws=0, losses=1, goals=11, n=5):
    return {
        "fact_id": f"{fixture_id}:TEAM_FORM:{team_id}:aabbccdd",
        "fixture_id": fixture_id,
        "fact_type": "TEAM_FORM",
        "text": f"{team_name} has gone {wins} wins, {draws} draws, {losses} loss with {goals} goals in their last {n} matches.",  # noqa: E501
        "values": {"wins": wins, "draws": draws, "losses": losses, "goals_for": goals, "n": n},
        "display": {
            "wins": str(wins),
            "draws": str(draws),
            "losses": str(losses),
            "goals_for": str(goals),
            "n": str(n),
        },
        "qualifiers": [f"last {n}"],
        "subjects": [{"kind": "team", "id": team_id, "name": team_name}],
        "salience": 0.8,
    }


def _season_rank_fact(
    fixture_id, team_id, team_name, pts_rank, points, gf, ga, games, season="2026", tied=False
):
    tied_str = "tied for " if tied else ""
    suffix = (
        "st" if pts_rank == 1 else ("nd" if pts_rank == 2 else ("rd" if pts_rank == 3 else "th"))
    )
    return {
        "fact_id": f"{fixture_id}:SEASON_RANK:{team_id}:srxxxxxx",
        "fixture_id": fixture_id,
        "fact_type": "SEASON_RANK",
        "text": f"{team_name} is {tied_str}{pts_rank}{suffix} in MLS with {points} points ({gf} goals scored, {ga} conceded) through {games} regular-season matches.",  # noqa: E501
        "values": {
            "pts_rank": pts_rank,
            "points": points,
            "goals_for": gf,
            "goals_against": ga,
            "games_played": games,
            "n_teams": 30,
        },
        "display": {
            "rank": f"{tied_str}{pts_rank}{suffix}",
            "points": str(points),
            "goals_for": str(gf),
            "goals_against": str(ga),
            "games_played": str(games),
            "season_year": season,
        },
        "qualifiers": [f"{season} season", "regular season", "MLS"],
        "subjects": [{"kind": "team", "id": team_id, "name": team_name}],
        "salience": 0.9,
    }


def _streak_fact(fixture_id, team_id, team_name, length, streak_type):
    """streak_type: 'unbeaten run', 'winless run', 'winning streak', 'scoring streak'"""
    return {
        "fact_id": f"{fixture_id}:STREAK:{team_id}:{streak_type[:4]}xxxx",
        "fixture_id": fixture_id,
        "fact_type": "STREAK",
        "text": f"{team_name} is on a {length}-match {streak_type}.",
        "values": {"streak_length": length},
        "display": {"streak_length": str(length)},
        "qualifiers": [streak_type],
        "subjects": [{"kind": "team", "id": team_id, "name": team_name}],
        "salience": 0.75,
    }


def _claim(cid, text, fact_ids, section="form"):
    return {"claim_id": cid, "section": section, "text": text, "fact_ids": fact_ids}


def _make_dcu_store():
    """Minimal store: D.C. United (home) vs St. Louis City SC (away)."""
    from datetime import datetime, timezone

    from matchday.data.store import DataStore

    UTC = timezone.utc
    games = pl.DataFrame(
        {
            "game_id": ["2lqROePJQr"],
            "date_time_utc": [datetime(2026, 5, 16, 23, 30, tzinfo=UTC)],
            "home_team_id": ["tDCU"],
            "away_team_id": ["tSTL"],
            "home_score": [0],
            "away_score": [0],
            "season_name": ["2026"],
            "knockout_game": [False],
            "status": ["FullTime"],
        }
    )
    teams = pl.DataFrame(
        {
            "team_id": ["tDCU", "tSTL", "tATL"],
            "team_name": ["D.C. United", "St. Louis City SC", "Atlanta United FC"],
            "team_short_name": ["DC United", "St. Louis", "Atlanta United"],
            "team_abbreviation": ["DCU", "STL", "ATL"],
            "competition": ["mls", "mls", "mls"],
        }
    )
    players = pl.DataFrame({"player_id": [], "player_name": []})
    empty_txg = pl.DataFrame(
        {
            c: []
            for c in [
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
        }
    )
    empty_pxg = pl.DataFrame(
        {
            c: []
            for c in [
                "player_id",
                "game_id",
                "team_id",
                "date_time_utc",
                "goals",
                "xgoals",
                "minutes_played",
                "season_name",
            ]
        }
    )
    return DataStore.from_frames(games, teams, players, empty_txg, empty_pxg)


def _make_nycfc_store():
    """Toronto FC (home) vs NYCFC (away)."""
    from datetime import datetime, timezone

    from matchday.data.store import DataStore

    UTC = timezone.utc
    games = pl.DataFrame(
        {
            "game_id": ["N6MmgzGWqE"],
            "date_time_utc": [datetime(2026, 8, 29, 23, 30, tzinfo=UTC)],
            "home_team_id": ["tTFC"],
            "away_team_id": ["tNYC"],
            "home_score": [0],
            "away_score": [0],
            "season_name": ["2026"],
            "knockout_game": [False],
            "status": ["FullTime"],
        }
    )
    teams = pl.DataFrame(
        {
            "team_id": ["tTFC", "tNYC", "tRBNY"],
            "team_name": ["Toronto FC", "New York City FC", "New York Red Bulls"],
            "team_short_name": ["Toronto", "NYCFC", "Red Bulls"],
            "team_abbreviation": ["TOR", "NYC", "RBNY"],
            "competition": ["mls", "mls", "mls"],
        }
    )
    players = pl.DataFrame({"player_id": [], "player_name": []})
    empty_txg = pl.DataFrame(
        {
            c: []
            for c in [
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
        }
    )
    empty_pxg = pl.DataFrame(
        {
            c: []
            for c in [
                "player_id",
                "game_id",
                "team_id",
                "date_time_utc",
                "goals",
                "xgoals",
                "minutes_played",
                "season_name",
            ]
        }
    )
    return DataStore.from_frames(games, teams, players, empty_txg, empty_pxg)


def _make_mnu_store():
    """Minnesota United FC (home) vs Sporting KC (away)."""
    from datetime import datetime, timezone

    from matchday.data.store import DataStore

    UTC = timezone.utc
    games = pl.DataFrame(
        {
            "game_id": ["7VqGXPWdQv"],
            "date_time_utc": [datetime(2026, 10, 28, 0, 30, tzinfo=UTC)],
            "home_team_id": ["tMNU"],
            "away_team_id": ["tSKC"],
            "home_score": [0],
            "away_score": [0],
            "season_name": ["2026"],
            "knockout_game": [False],
            "status": ["FullTime"],
        }
    )
    teams = pl.DataFrame(
        {
            "team_id": ["tMNU", "tSKC", "tATL"],
            "team_name": ["Minnesota United FC", "Sporting Kansas City", "Atlanta United FC"],
            "team_short_name": ["Minnesota United", "Sporting KC", "Atlanta United"],
            "team_abbreviation": ["MIN", "SKC", "ATL"],
            "competition": ["mls", "mls", "mls"],
        }
    )
    players = pl.DataFrame({"player_id": [], "player_name": []})
    empty_txg = pl.DataFrame(
        {
            c: []
            for c in [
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
        }
    )
    empty_pxg = pl.DataFrame(
        {
            c: []
            for c in [
                "player_id",
                "game_id",
                "team_id",
                "date_time_utc",
                "goals",
                "xgoals",
                "minutes_played",
                "season_name",
            ]
        }
    )
    return DataStore.from_frames(games, teams, players, empty_txg, empty_pxg)


# ===========================================================================
# Fix 1 — Name lexicon
# ===========================================================================


def test_name_dcu_united_fixture_team_pass():
    """'D.C. United' in claim with D.C. United as fixture team must not flag NAME.

    Regression: 'united' alias used to map to Atlanta United FC, causing every
    claim that mentioned 'united' (even as part of 'D.C. United') to flag NAME.
    Source: review_flagged_v1.csv rows for fixture 2lqROePJQr.
    """
    store = _make_dcu_store()
    fact = _team_form_fact("2lqROePJQr", "tDCU", "D.C. United")
    claim = _claim(
        "C01",
        "D.C. United host St. Louis City SC on May 16, 2026 at 7:30 PM ET.",
        [fact["fact_id"]],
    )
    results = verify_claims([claim], [fact], _FIXTURE_DCU, store=store)
    assert ErrorType.NAME not in results[0].error_types, results[0].reason


def test_name_new_york_time_phrase_pass():
    """'New York time' in a claim must not flag NAME.

    Regression: 'New York' was a short_name for both NYCFC and RBNY; it matched
    inside the phrase 'New York time', producing a false NAME flag.
    Source: review_flagged_v1.csv (multiple fixtures with 'New York time' in C01/C02).
    """
    store = _make_nycfc_store()
    # Cite the fixture context (team IDs are both fixture teams)
    fc_fact = {
        "fact_id": "N6MmgzGWqE:FIXTURE_CONTEXT:fixture:ab12cd34",
        "fixture_id": "N6MmgzGWqE",
        "fact_type": "FIXTURE_CONTEXT",
        "text": "Toronto FC host New York City FC on August 29, 2026 at 7:30 PM ET.",
        "values": {"home_team_id": "tTFC", "away_team_id": "tNYC"},
        "display": {"kickoff": "August 29, 2026 at 7:30 PM ET"},
        "qualifiers": ["kickoff", "fixture context"],
        "subjects": [
            {"kind": "team", "id": "tTFC", "name": "Toronto FC"},
            {"kind": "team", "id": "tNYC", "name": "New York City FC"},
        ],
        "salience": 1.0,
    }
    claim = _claim(
        "C02", "The match kicks off in New York time on August 29, 2026.", [fc_fact["fact_id"]]
    )
    results = verify_claims([claim], [fc_fact], _FIXTURE_NYCFC, store=store)
    assert ErrorType.NAME not in results[0].error_types, results[0].reason


def test_name_new_york_city_fc_full_name_pass():
    """'New York City FC' as fixture team must not flag NAME.

    Regression: 'New York' (ambiguous short name shared by NYCFC and RBNY) matched
    inside 'New York City FC', causing a false NAME flag even when NYCFC is a
    fixture team.
    Source: review_flagged_v1.csv rows for fixture N6MmgzGWqE.
    """
    store = _make_nycfc_store()
    fact = _streak_fact("N6MmgzGWqE", "tNYC", "New York City FC", 10, "scoring streak")
    claim = _claim(
        "C03", "New York City FC has scored in 10 consecutive matches.", [fact["fact_id"]]
    )
    results = verify_claims([claim], [fact], _FIXTURE_NYCFC, store=store)
    assert ErrorType.NAME not in results[0].error_types, results[0].reason


def test_name_minnesota_united_fixture_team_pass():
    """'Minnesota United FC' as fixture team must not flag NAME.

    Regression: 'united' alias caused NAME flags for Minnesota United FC,
    just like D.C. United.
    Source: review_flagged_v1.csv rows for fixture 7VqGXPWdQv.
    """
    store = _make_mnu_store()
    fact = _season_rank_fact(
        "7VqGXPWdQv", "tMNU", "Minnesota United FC", 24, 35, 47, 55, 31, tied=True
    )
    claim = _claim(
        "C11",
        "Minnesota United FC is tied for 24th in MLS with 35 points through 31 regular-season matches.",  # noqa: E501
        [fact["fact_id"]],
    )
    results = verify_claims([claim], [fact], _FIXTURE_MNU, store=store)
    assert ErrorType.NAME not in results[0].error_types, results[0].reason


# ===========================================================================
# Fix 2 — Season year in display
# ===========================================================================


def test_number_season_year_in_display_pass():
    """Claim referencing '2026 season' must pass NUMBER when fact has season_year in display.

    Regression: season-scoped facts lacked the year in display, so '2026' extracted
    from claims like 'in the 2026 regular season' had no match in cited facts.
    Source: review_flagged_v1.csv (many FP rows with 'numbers not in cited facts: [2026.0]').
    """
    fact = _season_rank_fact("fx1", "tA", "Alpha FC", 6, 33, 37, 24, 18, season="2026")
    # fact["display"]["season_year"] == "2026" because _season_rank_fact sets it
    assert fact["display"].get("season_year") == "2026", "helper must set season_year in display"

    claim = _claim(
        "c1",
        "Alpha FC has scored 37 goals and conceded 24 in the 2026 regular season.",
        [fact["fact_id"]],
    )
    fixture = {
        "game_id": "fx1",
        "home_team_id": "tA",
        "away_team_id": "tB",
        "season_name": "2026",
        "knockout_game": False,
    }
    results = verify_claims([claim], [fact], fixture)
    assert ErrorType.NUMBER not in results[0].error_types, results[0].reason


# ===========================================================================
# Fix 3 — Nominal number patterns
# ===========================================================================


def test_extract_two_sides_nominal():
    """'two sides' must not produce 2.0.

    Source: review_flagged_v1.csv C08 for fixture N6MmgzGWqE:
    'final score of the last meeting was 1-1 between the two sides.'
    """
    nums = extract_claim_numbers("final score 1-1 between the two sides")
    assert 2.0 not in nums, f"'two sides' should be nominal, got {nums}"
    assert 1.0 in nums, "1 from '1-1' must still be extracted"


def test_extract_two_teams_nominal():
    """'two teams' must not produce 2.0.

    Source: review_flagged_v1.csv C02 for fixture 7VqGXPWdQv:
    'The match features two teams both sitting in the bottom half...'
    """
    nums = extract_claim_numbers("the match features two teams both sitting in the bottom half")
    assert 2.0 not in nums, f"'two teams' should be nominal, got {nums}"


def test_extract_first_n_matches_nominal():
    """'first 8 matches' must not produce 1.0; 8 must still be extracted.

    Source: review_flagged_v1.csv C11 for fixture 7VqGXPjeQv:
    'Austin FC has scored 11 goals ... through their first 8 regular-season matches.'
    """
    nums = extract_claim_numbers("scored 11 goals through their first 8 regular-season matches")
    assert 1.0 not in nums, f"'first' before digit should be nominal, got {nums}"
    assert 8.0 in nums, "8 must still be extracted"
    assert 11.0 in nums, "11 must still be extracted"


def test_number_two_sides_claim_pass():
    """'1-1 between the two sides' must not produce a NUMBER fail.

    Source: review_flagged_v1.csv C08 N6MmgzGWqE:
    'The final score of the last meeting was 1-1 between the two sides.'
    """
    fact = {
        "fact_id": "fx:LAST_MEETING:tA:tB:xxxxxxxx",
        "fixture_id": "fx",
        "fact_type": "LAST_MEETING",
        "text": "Last met 1-1.",
        "values": {"home_score": 1, "away_score": 1},
        "display": {"score": "1-1"},
        "qualifiers": ["regular season"],
        "subjects": [
            {"kind": "team", "id": "tA", "name": "Alpha FC"},
            {"kind": "team", "id": "tB", "name": "Beta FC"},
        ],
        "salience": 0.5,
    }
    claim = _claim(
        "c1",
        "The final score of the last meeting was 1-1 between the two sides.",
        [fact["fact_id"]],
    )
    fixture = {
        "game_id": "fx",
        "home_team_id": "tA",
        "away_team_id": "tB",
        "season_name": "2026",
        "knockout_game": False,
    }
    results = verify_claims([claim], [fact], fixture)
    assert ErrorType.NUMBER not in results[0].error_types, results[0].reason


# ===========================================================================
# Fix 4 — CONTEXT window: "last N ... this season" is not a conflict
# ===========================================================================


_FACT_LAST5 = {
    "fact_id": "fx1:TEAM_FORM:tA:last5xxxx",
    "fixture_id": "fx1",
    "fact_type": "TEAM_FORM",
    "text": "Alpha FC has gone 4 wins, 1 draw, 0 losses in their last 5 matches.",
    "values": {"wins": 4, "draws": 1, "losses": 0, "goals_for": 11, "n": 5},
    "display": {"wins": "4", "draws": "1", "losses": "0", "goals_for": "11", "n": "5"},
    "qualifiers": ["last 5"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.8,
}

_FIXTURE_FX1 = {
    "game_id": "fx1",
    "home_team_id": "tA",
    "away_team_id": "tB",
    "kickoff": "2026-05-01T20:00:00Z",
    "season_name": "2026",
    "knockout_game": False,
}


def test_context_window_last5_this_season_combined_pass():
    """'last 5 matches this season' against a last-N fact must not flag CONTEXT.

    Regression: 'last 5 ... this season' was treated as a pure season claim,
    triggering a season-vs-last-N conflict.
    Source: review_flagged_v1.csv (e.g. fixture eVq36lyX5W C04).
    """
    claim = _claim(
        "c1",
        "Alpha FC has secured 4 wins and 1 draw in their last 5 matches this season.",
        [_FACT_LAST5["fact_id"]],
    )
    results = verify_claims([claim], [_FACT_LAST5], _FIXTURE_FX1)
    assert ErrorType.CONTEXT not in results[0].error_types, results[0].reason


def test_context_window_pure_this_season_cites_last5_fail():
    """Pure 'this season' claim (no 'last N') against only-last-N fact still flags CONTEXT.

    Ensures the fix is targeted: we only skip the flag when the claim also says 'last N'.
    """
    claim = _claim("c1", "Alpha FC has 4 wins this season.", [_FACT_LAST5["fact_id"]])
    results = verify_claims([claim], [_FACT_LAST5], _FIXTURE_FX1)
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CONTEXT in r.error_types


# ===========================================================================
# Fix 4 — CONTEXT outcome: support-based logic
# ===========================================================================


_FACT_UNBEATEN_A = {
    "fact_id": "fx1:STREAK:tA:unbeatxx",
    "fixture_id": "fx1",
    "fact_type": "STREAK",
    "text": "Alpha FC is on a 4-game unbeaten run.",
    "values": {"streak_length": 4},
    "display": {"streak_length": "4"},
    "qualifiers": ["unbeaten run"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.75,
}

_FACT_WINLESS_A = {
    "fact_id": "fx1:STREAK:tA:winlesxx",
    "fixture_id": "fx1",
    "fact_type": "STREAK",
    "text": "Alpha FC is on a 4-game winless run.",
    "values": {"streak_length": 4},
    "display": {"streak_length": "4"},
    "qualifiers": ["winless run"],
    "subjects": [{"kind": "team", "id": "tA", "name": "Alpha FC"}],
    "salience": 0.65,
}

_FACT_WINLESS_B = {
    "fact_id": "fx1:STREAK:tB:winlesxx",
    "fixture_id": "fx1",
    "fact_type": "STREAK",
    "text": "Beta FC has gone 4 matches without a win.",
    "values": {"streak_length": 4},
    "display": {"streak_length": "4"},
    "qualifiers": ["winless run"],
    "subjects": [{"kind": "team", "id": "tB", "name": "Beta FC"}],
    "salience": 0.65,
}


def test_context_outcome_unbeaten_plus_winless_same_team_pass():
    """'unbeaten despite their winless streak' with both facts for same team must pass.

    Regression: a team with all draws is simultaneously unbeaten and winless.
    Source: review_flagged_v1.csv fixture 0x5gxzkXq7:
    'Seattle Sounders FC is on a 4-game unbeaten run despite their winless streak.'
    """
    claim = _claim(
        "c1",
        "Alpha FC is on a 4-game unbeaten run despite their winless streak.",
        [_FACT_UNBEATEN_A["fact_id"], _FACT_WINLESS_A["fact_id"]],
    )
    results = verify_claims([claim], [_FACT_UNBEATEN_A, _FACT_WINLESS_A], _FIXTURE_FX1)
    assert ErrorType.CONTEXT not in results[0].error_types, results[0].reason


def test_context_outcome_unbeaten_different_subjects_pass():
    """'Alpha FC unbeaten while Beta FC winless' with one fact each must pass.

    Regression: the verifier saw 'unbeaten' in claim and 'winless run' in fact_quals
    (from Beta's fact) and flagged it, even though Alpha's unbeaten fact was also cited.
    Source: review_flagged_v1.csv fixture N6MmgzGWqE C3 (Toronto/NYCFC).
    """
    claim = _claim(
        "c1",
        "Alpha FC is on a 4-game unbeaten run while Beta FC has gone 4 matches without a win.",
        [_FACT_UNBEATEN_A["fact_id"], _FACT_WINLESS_B["fact_id"]],
    )
    results = verify_claims([claim], [_FACT_UNBEATEN_A, _FACT_WINLESS_B], _FIXTURE_FX1)
    assert ErrorType.CONTEXT not in results[0].error_types, results[0].reason


def test_context_outcome_unbeaten_no_support_still_fails():
    """'unbeaten' claim citing only a winless fact (no unbeaten support) still fails.

    Ensures the original True Positive is preserved after the fix.
    """
    claim = _claim("c1", "Beta FC has gone unbeaten in 4 matches.", [_FACT_WINLESS_B["fact_id"]])
    results = verify_claims([claim], [_FACT_UNBEATEN_A, _FACT_WINLESS_B], _FIXTURE_FX1)
    r = results[0]
    assert r.status == VerifyStatus.FAILED
    assert ErrorType.CONTEXT in r.error_types


@pytest.mark.xfail(
    reason=(
        "Known limitation: CONTEXT outcome check is support-based, not subject-scoped. "
        "A claim asserting Beta FC is unbeaten, citing Alpha FC's unbeaten fact plus "
        "Beta FC's winless fact, incorrectly passes because an 'unbeaten run' qualifier "
        "exists in the cited set. See evals/MUTATIONS.md 'Known limitations'."
    ),
    strict=True,
)
def test_context_outcome_xfail_cross_subject():
    """xfail: 'Beta FC is unbeaten' citing Alpha's unbeaten + Beta's winless fact.

    Should fail CONTEXT (the unbeaten support is for a different subject),
    but currently passes because support-based logic is not subject-scoped.
    """
    claim = _claim(
        "c1",
        "Beta FC is on a 4-game unbeaten run.",
        [_FACT_UNBEATEN_A["fact_id"], _FACT_WINLESS_B["fact_id"]],
    )
    results = verify_claims([claim], [_FACT_UNBEATEN_A, _FACT_WINLESS_B], _FIXTURE_FX1)
    # This SHOULD fail CONTEXT, but currently does not.
    assert ErrorType.CONTEXT in results[0].error_types


# ===========================================================================
# Fix 5 — RunRecord carries retrieved_facts
# ===========================================================================


def test_runrecord_has_retrieved_facts_field():
    """RunRecord must accept and round-trip retrieved_facts."""
    record = RunRecord(
        fixture_id="fx1",
        model="small",
        think=False,
        num_ctx=8192,
        loop=False,
        node_timings={"finalize": 0.1},
        token_counts=[],
        parse_failures=0,
        claims=[],
        retrieved_facts=[{"fact_id": "fx1:TEST:tA:00000000", "text": "test"}],
    )
    assert record.retrieved_facts[0]["fact_id"] == "fx1:TEST:tA:00000000"


def test_runrecord_retrieved_facts_defaults_to_empty():
    """RunRecord.retrieved_facts defaults to [] for backward compat."""
    record = RunRecord(
        fixture_id="fx1",
        model="small",
        think=False,
        num_ctx=8192,
        loop=False,
        node_timings={},
        token_counts=[],
        parse_failures=0,
        claims=[],
    )
    assert record.retrieved_facts == []


# ===========================================================================
# Fix 6 — Mutation pool git_sha and dirty filters
# ===========================================================================


def test_load_base_runs_filters_dirty(tmp_path, monkeypatch):
    """_load_base_runs must exclude runs where dirty=True."""
    import json as _json

    runs_file = tmp_path / "runs.jsonl"
    sha = "abc1234"
    # One clean run, one dirty run, same experiment/fixture/model
    clean = {
        "run_id": "clean-1",
        "created_at": "2026-12-16T10:00:00+00:00",
        "fixture_id": "fx1",
        "model": "small",
        "experiment": "mutation_base",
        "git_sha": sha,
        "dirty": False,
        "claims": [],
        "node_timings": {},
        "token_counts": [],
        "parse_failures": 0,
        "think": False,
        "num_ctx": 8192,
        "loop": False,
    }
    dirty = {
        "run_id": "dirty-1",
        "created_at": "2026-12-16T11:00:00+00:00",
        "fixture_id": "fx2",
        "model": "small",
        "experiment": "mutation_base",
        "git_sha": sha,
        "dirty": True,
        "claims": [],
        "node_timings": {},
        "token_counts": [],
        "parse_failures": 0,
        "think": False,
        "num_ctx": 8192,
        "loop": False,
    }
    runs_file.write_text(_json.dumps(clean) + "\n" + _json.dumps(dirty) + "\n")

    # Monkeypatch RUNS_FILE inside the module
    import evals.run_mutation as rm

    monkeypatch.setattr(rm, "RUNS_FILE", runs_file)
    # Monkeypatch git rev-parse to return our sha
    monkeypatch.setattr(rm, "_load_base_runs", rm._load_base_runs)

    runs = rm._load_base_runs(git_sha=sha)
    assert len(runs) == 1
    assert runs[0]["run_id"] == "clean-1"


def test_load_base_runs_filters_wrong_sha(tmp_path, monkeypatch):
    """_load_base_runs must exclude runs from a different git sha."""
    import json as _json

    runs_file = tmp_path / "runs.jsonl"
    target_sha = "abc1234"
    other_sha = "def5678"
    run_target = {
        "run_id": "r-target",
        "created_at": "2026-12-16T10:00:00+00:00",
        "fixture_id": "fx1",
        "model": "small",
        "experiment": "mutation_base",
        "git_sha": target_sha,
        "dirty": False,
        "claims": [],
        "node_timings": {},
        "token_counts": [],
        "parse_failures": 0,
        "think": False,
        "num_ctx": 8192,
        "loop": False,
    }
    run_other = {
        "run_id": "r-other",
        "created_at": "2026-12-16T11:00:00+00:00",
        "fixture_id": "fx2",
        "model": "small",
        "experiment": "mutation_base",
        "git_sha": other_sha,
        "dirty": False,
        "claims": [],
        "node_timings": {},
        "token_counts": [],
        "parse_failures": 0,
        "think": False,
        "num_ctx": 8192,
        "loop": False,
    }
    runs_file.write_text(_json.dumps(run_target) + "\n" + _json.dumps(run_other) + "\n")

    import evals.run_mutation as rm

    monkeypatch.setattr(rm, "RUNS_FILE", runs_file)

    runs = rm._load_base_runs(git_sha=target_sha)
    assert len(runs) == 1
    assert runs[0]["run_id"] == "r-target"


def test_reverify_matches_status_by_position_when_ids_repeat():
    """A flagged claim keeps its status when a later claim with the same id passes."""
    import evals.run_mutation as rm

    from tests.test_step5 import FAKE_FACT_1, _make_store

    def claim(text: str) -> dict:
        return {
            "claim_id": "C1",
            "section": "form",
            "text": text,
            "fact_ids": [FAKE_FACT_1["fact_id"]],
        }

    run = {
        "run_id": "r1",
        "model": "small",
        "fixture_id": "fx_test",
        "claims": [claim("Alpha FC has 9 wins."), claim("Alpha FC has 3 wins.")],
        "retrieved_facts": [FAKE_FACT_1],
    }
    all_claims, verified, _ = rm._reverify_runs([run], _make_store())
    assert [c["status"] for c in all_claims] == ["FAILED", "VERIFIED"]
    assert [c["claim"]["text"] for c in verified] == ["Alpha FC has 3 wins."]
