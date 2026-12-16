"""Registry of `values` keys per fact type.

Each entry documents the keys present in `Fact.values` for that fact type.
Number-safe generation references these as slots, e.g. {F3.wins}.
Do not rename keys without updating this registry.
"""

from __future__ import annotations

from matchday.facts.models import FactType

# Maps FactType -> dict of key -> description.
# Every key listed here must be present in every Fact of that type.
VALUES_REGISTRY: dict[FactType, dict[str, str]] = {
    FactType.TEAM_FORM: {
        "wins": "wins in the window",
        "draws": "draws in the window",
        "losses": "losses in the window",
        "goals_for": "goals scored in the window",
        "goals_against": "goals conceded in the window",
        "n": "number of games in the window",
    },
    FactType.STREAK: {
        "streak_length": "number of consecutive games in the streak",
        "streak_type": "type of streak: 'winning', 'unbeaten', or 'winless'",
    },
    FactType.HOME_AWAY_RECORD: {
        "wins": "wins in home/away games this season",
        "draws": "draws in home/away games this season",
        "losses": "losses in home/away games this season",
        "goals_for": "goals scored in home/away games this season",
        "goals_against": "goals conceded in home/away games this season",
        "n": "number of home/away games this season",
    },
    FactType.HEAD_TO_HEAD: {
        "home_wins": "wins for the home team across all H2H games",
        "away_wins": "wins for the away team across all H2H games",
        "draws": "draws across all H2H games",
        "n": "total H2H games since 2013",
    },
    FactType.SEASON_RANK: {
        "pts_rank": "points rank among all teams (1 = best)",
        "points": "total points",
        "goals_for": "total goals scored",
        "goals_against": "total goals conceded",
        "games_played": "regular-season games played",
        "n_teams": "total teams in the standings",
    },
    FactType.XG_DELTA: {
        "xg_for": "expected goals for in the window",
        "xg_against": "expected goals against in the window",
        "xg_diff": "xG for minus xG against (signed)",
        "n": "number of games in the window",
    },
    FactType.PLAYER_SCORING: {
        "goals": "goals scored by the player in the window",
        "xg": "expected goals for the player in the window",
        "n": "number of games in the window",
    },
    FactType.LAST_MEETING: {
        "home_score": "goals scored by the home team in the last meeting",
        "away_score": "goals scored by the away team in the last meeting",
    },
    FactType.FIXTURE_CONTEXT: {},
}
