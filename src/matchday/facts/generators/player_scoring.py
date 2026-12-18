"""PLAYER_SCORING generator: top 3 scorers per team (>= 3 goals), season total and last 5.

Team lead: `team_lead` is "sole" when the player has more season goals for the team than
any teammate as of kickoff, "tied" when one or more teammates have the same top total,
and "none" otherwise. The text states the lead only for "sole" and "tied".
"""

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
        team_max = int(totals["season_goals"].max())
        n_at_max = totals.filter(pl.col("season_goals") == team_max).height
        # Every team game this season that the comparison used (for source and leakage).
        team_game_ids = sorted(set(pxg["game_id"].to_list()))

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

            team_lead = _team_lead(season_goals, team_max, n_at_max)
            text = _scoring_text(pname, tname, season_goals, last5_goals, last5_apps, team_lead)

            # salience: goals per game normalized to 0.8 g/game = 1.0
            goals_per_game = season_goals / appearances if appearances > 0 else 0.0
            salience = min(goals_per_game / 0.8, 1.0)

            # fact_id hashes the identity keys only, so ids do not change with the flag.
            id_values: dict = {
                "season_goals": season_goals,
                "last5_goals": last5_goals,
                "last5_apps": last5_apps,
            }
            values: dict = {**id_values, "team_lead": team_lead}
            qualifiers = [f"{fixture.season_name} season"]
            if team_lead == "sole":
                qualifiers.append("team leader")
            elif team_lead == "tied":
                qualifiers.append("tied for team lead")
            display: dict[str, str] = {
                "season_goals": str(season_goals),
                "last5_goals": str(last5_goals),
                "last5_apps": str(last5_apps),
                "season_year": str(fixture.season_name),
            }

            facts.append(
                Fact(
                    fact_id=fact_id(fixture.game_id, FactType.PLAYER_SCORING, pid, id_values),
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
                    qualifiers=qualifiers,
                    salience=round(salience, 4),
                    source=SourceRef(
                        table="player_xgoals_by_game",
                        filters={
                            "team_id": team_id,
                            "player_id": pid,
                            "season_name": fixture.season_name,
                        },
                        game_ids=team_game_ids,
                    ),
                )
            )

    return facts


def _team_lead(goals: int, team_max: int, n_at_max: int) -> str:
    """Return "sole", "tied" or "none" for a player's season goals against the team top."""
    if goals < team_max:
        return "none"
    return "sole" if n_at_max == 1 else "tied"


def _scoring_text(
    pname: str, tname: str, goals: int, last5_goals: int, last5_apps: int, team_lead: str
) -> str:
    recent = f"({last5_goals} in his last {last5_apps} appearances)"
    if team_lead == "sole":
        return f"{pname} leads {tname} with {goals} goals this season {recent}."
    if team_lead == "tied":
        return f"{pname} is tied for the {tname} lead with {goals} goals this season {recent}."
    return f"{pname} has scored {goals} goals for {tname} this season {recent}."
