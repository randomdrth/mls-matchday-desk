"""TEAM_FORM generator: W-D-L and goals in last 5 matches for each team."""

from __future__ import annotations

from matchday.data.asof import get_games_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, pluralize, team_name, team_perspective


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return TEAM_FORM facts for home and away teams (last 5 matches each).

    Returns [] for a team if fewer than 5 prior games exist.
    May include knockout games; text notes this if so.
    """
    games_before = get_games_before(store, fixture.kickoff)
    facts: list[Fact] = []

    for team_id in [fixture.home_team_id, fixture.away_team_id]:
        tname = team_name(store, team_id)
        tgames = team_perspective(games_before, team_id)
        last5 = tgames.tail(5)
        if len(last5) < 5:
            continue

        wins = int((last5["goals_for"] > last5["goals_against"]).sum())
        draws = int((last5["goals_for"] == last5["goals_against"]).sum())
        losses = 5 - wins - draws
        gf = int(last5["goals_for"].sum())
        ga = int(last5["goals_against"].sum())
        has_ko = bool(last5["knockout_game"].any())

        record_text = (
            f"{pluralize(wins, 'win', 'wins')}, "
            f"{pluralize(draws, 'draw', 'draws')}, "
            f"{pluralize(losses, 'loss', 'losses')}"
        )
        text = (
            f"{tname} has gone {record_text} with {gf} goals scored "
            f"and {ga} conceded in their last 5 matches"
        )
        if has_ko:
            text += " (including playoff games)"
        text += "."

        points = wins * 3 + draws
        points_rate = points / 15.0  # max 15 points from 5 wins
        salience = abs(points_rate - 0.5) * 2.0

        qualifiers = ["last 5"]
        if has_ko:
            qualifiers.append("includes playoff games")

        values: dict = {
            "wins": wins,
            "draws": draws,
            "losses": losses,
            "goals_for": gf,
            "goals_against": ga,
            "n": 5,
        }
        display: dict[str, str] = {
            "wins": str(wins),
            "draws": str(draws),
            "losses": str(losses),
            "goals_for": str(gf),
            "goals_against": str(ga),
            "n": "5",
        }

        facts.append(
            Fact(
                fact_id=fact_id(fixture.game_id, FactType.TEAM_FORM, team_id, values),
                fixture_id=fixture.game_id,
                fact_type=FactType.TEAM_FORM,
                as_of=fixture.kickoff,
                subjects=[EntityRef(kind="team", id=team_id, name=tname)],
                text=text,
                values=values,
                display=display,
                qualifiers=qualifiers,
                salience=round(salience, 4),
                source=SourceRef(
                    table="games",
                    filters={"team_id": team_id, "n": 5},
                    game_ids=last5["game_id"].to_list(),
                ),
            )
        )

    return facts
