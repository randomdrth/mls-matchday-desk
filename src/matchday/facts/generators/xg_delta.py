"""XG_DELTA generator: season goals minus xG (over/under-performance)."""

from __future__ import annotations

import polars as pl

from matchday.data.asof import get_team_xg_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, team_name


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return XG_DELTA facts for home and away teams.

    Uses team_xgoals_by_game filtered to the fixture season. Returns [] if no data.
    xG is always rounded to 1 decimal in display and text.
    """
    facts: list[Fact] = []

    for team_id in [fixture.home_team_id, fixture.away_team_id]:
        tname = team_name(store, team_id)
        txg = get_team_xg_before(store, team_id, fixture.kickoff)

        if "season_name" in txg.columns:
            txg = txg.filter(pl.col("season_name") == fixture.season_name)

        if txg.is_empty():
            continue

        total_goals = int(txg["goals_for"].sum())
        total_xg = round(
            float(txg["xgoals_for"].cast(pl.Float64, strict=False).fill_null(0.0).sum()),
            1,
        )
        delta = round(total_goals - total_xg, 1)
        games_played = len(txg)

        sign = "+" if delta >= 0 else ""
        delta_str = f"{sign}{delta}"
        magnitude = abs(delta)
        direction = "above" if delta >= 0 else "below"

        # Use unsigned magnitude in text so "-1.8 goals below" does not appear.
        text = (
            f"{tname} have scored {magnitude} goals {direction} expected xG this season "
            f"({total_goals} goals, {total_xg} xG across {games_played} matches)."
        )

        salience = min(magnitude / 15.0, 1.0)

        values: dict = {
            "delta": delta,
            "magnitude": magnitude,
            "goals": total_goals,
            "xg": total_xg,
            "games": games_played,
        }
        display: dict[str, str] = {
            "delta": delta_str,
            "magnitude": str(magnitude),
            "goals": str(total_goals),
            "xg": str(total_xg),
            "games": str(games_played),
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
                qualifiers=[f"{fixture.season_name} season"],
                salience=round(salience, 4),
                source=SourceRef(
                    table="team_xgoals_by_game",
                    filters={"team_id": team_id, "season_name": fixture.season_name},
                    game_ids=txg["game_id"].to_list(),
                ),
            )
        )

    return facts
