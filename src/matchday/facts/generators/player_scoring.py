"""PLAYER_SCORING generator: top 3 scorers per team (>= 3 goals), season total and last 5."""

from __future__ import annotations

import polars as pl

from matchday.data.asof import get_team_player_xg_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, player_name, team_name


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return PLAYER_SCORING facts for top 3 scorers (>= 3 goals) for each team.

    Season scope is the fixture season. Last 5 appearances are the 5 most recent
    games the player appeared in (for the same team, same season).
    """
    facts: list[Fact] = []

    for team_id in [fixture.home_team_id, fixture.away_team_id]:
        tname = team_name(store, team_id)
        pxg = get_team_player_xg_before(store, team_id, fixture.kickoff)

        if "season_name" in pxg.columns:
            pxg = pxg.filter(pl.col("season_name") == fixture.season_name)

        if pxg.is_empty():
            continue

        # Season totals per player
        totals = (
            pxg.group_by("player_id")
            .agg(pl.col("goals").sum().alias("season_goals"))
            .filter(pl.col("season_goals") >= 3)
            .sort("season_goals", descending=True)
        )

        if totals.is_empty():
            continue

        top3 = totals.head(3)

        for prow in top3.iter_rows(named=True):
            pid: str = prow["player_id"]
            season_goals = int(prow["season_goals"])

            pname = player_name(store, pid)

            # Last 5 appearances (minutes_played > 0 if column exists; sorted ascending)
            p_rows = pxg.filter(pl.col("player_id") == pid)
            if "minutes_played" in p_rows.columns:
                p_rows = p_rows.filter(pl.col("minutes_played") > 0)
            p_rows = p_rows.sort("date_time_utc")
            appearances = len(p_rows)
            last5 = p_rows.tail(5)
            last5_goals = int(last5["goals"].sum())
            last5_apps = len(last5)

            text = (
                f"{pname} has scored {season_goals} goals for {tname} this season "
                f"({last5_goals} in his last {last5_apps} appearances)."
            )

            # salience: goals per game normalized to 0.8 g/game = 1.0
            goals_per_game = season_goals / appearances if appearances > 0 else 0.0
            salience = min(goals_per_game / 0.8, 1.0)

            values: dict = {
                "season_goals": season_goals,
                "last5_goals": last5_goals,
                "last5_apps": last5_apps,
            }
            display: dict[str, str] = {
                "season_goals": str(season_goals),
                "last5_goals": str(last5_goals),
                "last5_apps": str(last5_apps),
                "season_year": str(fixture.season_name),
            }

            facts.append(
                Fact(
                    fact_id=fact_id(fixture.game_id, FactType.PLAYER_SCORING, pid, values),
                    fixture_id=fixture.game_id,
                    fact_type=FactType.PLAYER_SCORING,
                    as_of=fixture.kickoff,
                    subjects=[
                        EntityRef(kind="player", id=pid, name=pname),
                        EntityRef(kind="team", id=team_id, name=tname),
                    ],
                    text=text,
                    values=values,
                    display=display,
                    qualifiers=[f"{fixture.season_name} season"],
                    salience=round(salience, 4),
                    source=SourceRef(
                        table="player_xgoals_by_game",
                        filters={
                            "team_id": team_id,
                            "player_id": pid,
                            "season_name": fixture.season_name,
                        },
                        game_ids=p_rows["game_id"].to_list(),
                    ),
                )
            )

    return facts
