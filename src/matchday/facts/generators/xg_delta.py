"""XG_DELTA generator: season goals (excluding own goals) vs xG."""

from __future__ import annotations

import polars as pl

from matchday.data.asof import get_team_player_xg_before, get_team_xg_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, team_name


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return XG_DELTA facts for home and away teams.

    Goals are taken from player_xgoals_by_game (player-attributed goals only,
    excluding own goals conceded by the opponent). xG is from team_xgoals_by_game.
    Text always says 'excluding own goals' for transparency.
    Returns [] if no team xG data exists for a team.
    """
    facts: list[Fact] = []

    for team_id in [fixture.home_team_id, fixture.away_team_id]:
        tname = team_name(store, team_id)

        # xG from team table
        txg = get_team_xg_before(store, team_id, fixture.kickoff)
        if "season_name" in txg.columns:
            txg = txg.filter(pl.col("season_name") == fixture.season_name)
        if txg.is_empty():
            continue

        # Non-own-goal goals from player table
        pxg = get_team_player_xg_before(store, team_id, fixture.kickoff)
        if "season_name" in pxg.columns:
            pxg = pxg.filter(pl.col("season_name") == fixture.season_name)
        player_goals = int(pxg["goals"].sum()) if not pxg.is_empty() else 0

        total_xg = round(
            float(txg["xgoals_for"].cast(pl.Float64, strict=False).fill_null(0.0).sum()),
            1,
        )
        delta = round(player_goals - total_xg, 1)
        magnitude = round(abs(delta), 1)
        games_played = len(txg)

        sign = "+" if delta >= 0 else ""
        delta_str = f"{sign}{delta}"
        direction = "above" if delta > 0 else ("below" if delta < 0 else "as")

        if delta == 0:
            suffix = "matching expected"
        else:
            suffix = f"{magnitude} {direction} expected"

        text = (
            f"{tname} has scored {player_goals} goals from {total_xg} xG this season, "
            f"excluding own goals ({suffix})."
        )

        salience = min(magnitude / 15.0, 1.0)

        values: dict = {
            "delta": delta,
            "magnitude": magnitude,
            "goals": player_goals,
            "xg": total_xg,
            "games": games_played,
        }
        display: dict[str, str] = {
            "delta": delta_str,
            "magnitude": str(magnitude),
            "goals": str(player_goals),
            "xg": str(total_xg),
            "games": str(games_played),
            "season_year": str(fixture.season_name),
        }

        facts.append(
            Fact(
                fact_id=fact_id(fixture.game_id, FactType.XG_DELTA, team_id, values),
                fixture_id=fixture.game_id,
                fact_type=FactType.XG_DELTA,
                as_of=fixture.kickoff,
                subjects=[EntityRef(kind="team", id=team_id, name=tname)],
                text=text,
                values=values,
                display=display,
                qualifiers=[f"{fixture.season_name} season", "excluding own goals"],
                salience=round(salience, 4),
                source=SourceRef(
                    table="team_xgoals_by_game",
                    filters={"team_id": team_id, "season_name": fixture.season_name},
                    game_ids=txg["game_id"].to_list(),
                ),
            )
        )

    return facts
