"""Registry of `values` keys per fact type.

Each entry documents the keys present in `Fact.values` for that fact type.
Number-safe generation references these as slots, e.g. {F3.wins}.
Do not rename keys without updating this registry.
"""

from __future__ import annotations

from matchday.facts.models import FactType

# Maps FactType -> dict of key -> description.
# Every Fact of a type has exactly the keys listed here (tests/test_step11a.py checks).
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
        "length": "number of consecutive games in the streak",
        "subtype": "'winning', 'unbeaten', 'winless', 'scoring' or 'clean_sheet'",
        "season_scoped": "'yes' if every streak game is a regular-season game this season",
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
        "team_a_wins": "wins for the fixture home team across all meetings in scope",
        "team_b_wins": "wins for the fixture away team across all meetings in scope",
        "draws": "draws across all meetings in scope",
        "total": "number of meetings in scope",
        "since_year": "first year of the scope (2013, or the year of the first meeting)",
        "ko_count": "number of playoff meetings in scope",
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
        "delta": "season goals (excluding own goals) minus xG, signed",
        "magnitude": "absolute value of delta",
        "goals": "season goals scored, excluding own goals",
        "xg": "season expected goals for",
        "games": "number of games in the season window",
    },
    FactType.PLAYER_SCORING: {
        "season_goals": "goals for the team this season",
        "last5_goals": "goals in the player's last 5 appearances (or fewer)",
        "last5_apps": "number of appearances in that window (at most 5)",
        "team_lead": "'sole', 'tied' or 'none': team goal lead this season as of kickoff",
    },
    FactType.LAST_MEETING: {
        "date_str": "date of the last meeting, as written in text",
        "home_team_id": "home team in the last meeting",
        "away_team_id": "away team in the last meeting",
        "home_score": "goals scored by the home team in the last meeting",
        "away_score": "goals scored by the away team in the last meeting",
        "knockout": "1 if the last meeting was a playoff game, else 0",
    },
    FactType.FIXTURE_CONTEXT: {
        "home_team_id": "fixture home team",
        "away_team_id": "fixture away team",
        "kickoff_date": "kickoff date in New York time, as written in text",
        "kickoff_time_et": "kickoff time in New York time, as written in text",
        "kickoff_day": "kickoff day of month (New York time)",
        "kickoff_month": "kickoff month (New York time)",
        "kickoff_year": "kickoff year (New York time)",
        "kickoff_hour": "kickoff hour, 24-hour clock (New York time)",
        "kickoff_minute": "kickoff minute (New York time)",
    },
}
