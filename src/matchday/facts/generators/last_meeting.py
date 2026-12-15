"""LAST_MEETING generator: most recent meeting between the two fixture teams."""

from __future__ import annotations

import zoneinfo

import polars as pl

from matchday.data.asof import get_games_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, team_name

_NY = zoneinfo.ZoneInfo("America/New_York")

MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return a LAST_MEETING fact for the most recent game between the two teams.

    Returns [] if the teams have never met before kickoff.
    Fact includes: New York date, which team was home (venue), final score,
    and regular season vs. playoff label.  Salience is fixed at 0.5.
    """
    games_before = get_games_before(store, fixture.kickoff)
    tid_a = fixture.home_team_id
    tid_b = fixture.away_team_id

    h2h = games_before.filter(
        ((pl.col("home_team_id") == tid_a) & (pl.col("away_team_id") == tid_b))
        | ((pl.col("home_team_id") == tid_b) & (pl.col("away_team_id") == tid_a))
    ).sort("date_time_utc")

    if h2h.is_empty():
        return []

    row = h2h.tail(1).row(0, named=True)

    name_a = team_name(store, tid_a)
    name_b = team_name(store, tid_b)

    # Date in New York timezone
    dt_utc = row["date_time_utc"]
    if dt_utc.tzinfo is None:
        import datetime

        dt_utc = dt_utc.replace(tzinfo=datetime.timezone.utc)
    dt_ny = dt_utc.astimezone(_NY)
    date_str = f"{MONTHS[dt_ny.month - 1]} {dt_ny.day}, {dt_ny.year}"

    home_id = row["home_team_id"]
    away_id = row["away_team_id"]
    home_name = team_name(store, home_id)
    away_name = team_name(store, away_id)
    home_score = int(row["home_score"])
    away_score = int(row["away_score"])
    knockout = bool(row["knockout_game"])
    game_type = "playoff" if knockout else "regular season"

    text = (
        f"The last meeting was on {date_str}: {home_name} hosted {away_name} "
        f"({game_type}), final score {home_score}-{away_score}."
    )

    values: dict = {
        "date_str": date_str,
        "home_team_id": home_id,
        "away_team_id": away_id,
        "home_score": home_score,
        "away_score": away_score,
        "knockout": int(knockout),
    }
    display: dict[str, str] = {
        "date_str": date_str,
        "home_score": str(home_score),
        "away_score": str(away_score),
        "score": f"{home_score}-{away_score}",
    }
    qualifiers = [game_type, date_str]

    return [
        Fact(
            fact_id=fact_id(fixture.game_id, FactType.LAST_MEETING, f"{tid_a}:{tid_b}", values),
            fixture_id=fixture.game_id,
            fact_type=FactType.LAST_MEETING,
            as_of=fixture.kickoff,
            subjects=[
                EntityRef(kind="team", id=tid_a, name=name_a),
                EntityRef(kind="team", id=tid_b, name=name_b),
            ],
            text=text,
            values=values,
            display=display,
            qualifiers=qualifiers,
            salience=0.5,
            source=SourceRef(
                table="games",
                filters={"team_a": tid_a, "team_b": tid_b},
                game_ids=[row["game_id"]],
            ),
        )
    ]
