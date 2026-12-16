"""HOME_AWAY_RECORD generator: season-to-date home/away record (regular season only, >= 3 games)."""

from __future__ import annotations

import polars as pl

from matchday.config import settings
from matchday.data.asof import get_games_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, pluralize, team_name


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return HOME_AWAY_RECORD facts.

    Home team: their home record. Away team: their away record.
    Regular-season games only. Returns [] if fewer than 3 qualifying games.
    """
    _league = settings.league_display_name
    games_before = get_games_before(store, fixture.kickoff)
    reg = games_before.filter(
        (pl.col("knockout_game") == False) & (pl.col("season_name") == fixture.season_name)  # noqa: E712
    )
    facts: list[Fact] = []

    # Home team's home record
    hname = team_name(store, fixture.home_team_id)
    home_games = reg.filter(pl.col("home_team_id") == fixture.home_team_id)
    if len(home_games) >= 3:
        wins = int((home_games["home_score"] > home_games["away_score"]).sum())
        draws = int((home_games["home_score"] == home_games["away_score"]).sum())
        losses = len(home_games) - wins - draws
        gf = int(home_games["home_score"].sum())
        ga = int(home_games["away_score"].sum())
        n = len(home_games)

        record_text = (
            f"{pluralize(wins, 'win', 'wins')}, "
            f"{pluralize(draws, 'draw', 'draws')}, "
            f"{pluralize(losses, 'loss', 'losses')}"
        )
        text = (
            f"{hname} is {record_text} at home in {_league} regular-season play this season "
            f"({gf} goals scored, {ga} conceded in {n} matches)."
        )
        points = wins * 3 + draws
        points_rate = points / (n * 3)
        salience = abs(points_rate - 0.5) * 2.0 * min(n / 5.0, 1.0)

        values: dict = {
            "wins": wins,
            "draws": draws,
            "losses": losses,
            "goals_for": gf,
            "goals_against": ga,
            "n": n,
        }
        display: dict[str, str] = {
            "wins": str(wins),
            "draws": str(draws),
            "losses": str(losses),
            "goals_for": str(gf),
            "goals_against": str(ga),
            "n": str(n),
            "season_year": str(fixture.season_name),
        }

        facts.append(
            Fact(
                fact_id=fact_id(
                    fixture.game_id, FactType.HOME_AWAY_RECORD, fixture.home_team_id, values
                ),
                fixture_id=fixture.game_id,
                fact_type=FactType.HOME_AWAY_RECORD,
                as_of=fixture.kickoff,
                subjects=[EntityRef(kind="team", id=fixture.home_team_id, name=hname)],
                text=text,
                values=values,
                display=display,
                qualifiers=["home", f"{fixture.season_name} season", "regular season"],
                salience=round(salience, 4),
                source=SourceRef(
                    table="games",
                    filters={
                        "team_id": fixture.home_team_id,
                        "venue": "home",
                        "season": fixture.season_name,
                        "knockout_game": False,
                    },
                    game_ids=home_games["game_id"].to_list(),
                ),
            )
        )

    # Away team's away record
    aname = team_name(store, fixture.away_team_id)
    away_games = reg.filter(pl.col("away_team_id") == fixture.away_team_id)
    if len(away_games) >= 3:
        wins = int((away_games["away_score"] > away_games["home_score"]).sum())
        draws = int((away_games["away_score"] == away_games["home_score"]).sum())
        losses = len(away_games) - wins - draws
        gf = int(away_games["away_score"].sum())
        ga = int(away_games["home_score"].sum())
        n = len(away_games)

        record_text = (
            f"{pluralize(wins, 'win', 'wins')}, "
            f"{pluralize(draws, 'draw', 'draws')}, "
            f"{pluralize(losses, 'loss', 'losses')}"
        )
        text = (
            f"{aname} is {record_text} away from home in {_league} regular-season play this season "
            f"({gf} goals scored, {ga} conceded in {n} matches)."
        )
        points = wins * 3 + draws
        points_rate = points / (n * 3)
        salience = abs(points_rate - 0.5) * 2.0 * min(n / 5.0, 1.0)

        values = {
            "wins": wins,
            "draws": draws,
            "losses": losses,
            "goals_for": gf,
            "goals_against": ga,
            "n": n,
        }
        display = {
            "wins": str(wins),
            "draws": str(draws),
            "losses": str(losses),
            "goals_for": str(gf),
            "goals_against": str(ga),
            "n": str(n),
            "season_year": str(fixture.season_name),
        }

        facts.append(
            Fact(
                fact_id=fact_id(
                    fixture.game_id, FactType.HOME_AWAY_RECORD, fixture.away_team_id, values
                ),
                fixture_id=fixture.game_id,
                fact_type=FactType.HOME_AWAY_RECORD,
                as_of=fixture.kickoff,
                subjects=[EntityRef(kind="team", id=fixture.away_team_id, name=aname)],
                text=text,
                values=values,
                display=display,
                qualifiers=["away", f"{fixture.season_name} season", "regular season"],
                salience=round(salience, 4),
                source=SourceRef(
                    table="games",
                    filters={
                        "team_id": fixture.away_team_id,
                        "venue": "away",
                        "season": fixture.season_name,
                        "knockout_game": False,
                    },
                    game_ids=away_games["game_id"].to_list(),
                ),
            )
        )

    return facts
