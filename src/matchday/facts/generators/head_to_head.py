"""HEAD_TO_HEAD generator: record between the two fixture teams since 2013."""

from __future__ import annotations

import polars as pl

from matchday.data.asof import get_games_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, team_name


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return a HEAD_TO_HEAD fact covering all meetings since 2013 (the dataset start).

    Returns [] if the teams have never met before kickoff.
    Text reflects the perspective of the fixture's home team.
    """
    games_before = get_games_before(store, fixture.kickoff)
    tid_a = fixture.home_team_id
    tid_b = fixture.away_team_id

    h2h = games_before.filter(
        ((pl.col("home_team_id") == tid_a) & (pl.col("away_team_id") == tid_b))
        | ((pl.col("home_team_id") == tid_b) & (pl.col("away_team_id") == tid_a))
    )

    if h2h.is_empty():
        return []

    total = len(h2h)
    a_wins = int(
        h2h.filter(
            ((pl.col("home_team_id") == tid_a) & (pl.col("home_score") > pl.col("away_score")))
            | ((pl.col("away_team_id") == tid_a) & (pl.col("away_score") > pl.col("home_score")))
        ).height
    )
    b_wins = int(
        h2h.filter(
            ((pl.col("home_team_id") == tid_b) & (pl.col("home_score") > pl.col("away_score")))
            | ((pl.col("away_team_id") == tid_b) & (pl.col("away_score") > pl.col("home_score")))
        ).height
    )
    draws = total - a_wins - b_wins

    name_a = team_name(store, tid_a)
    name_b = team_name(store, tid_b)

    if a_wins > b_wins:
        text = (
            f"{name_a} lead {name_b} {a_wins}-{b_wins} ({draws} draws) "
            f"in {total} meetings since 2013."
        )
    elif b_wins > a_wins:
        text = (
            f"{name_a} trail {name_b} {a_wins}-{b_wins} ({draws} draws) "
            f"in {total} meetings since 2013."
        )
    else:
        text = (
            f"{name_a} and {name_b} are level at {a_wins} wins apiece ({draws} draws) "
            f"in {total} meetings since 2013."
        )

    dominant_wins = max(a_wins, b_wins)
    dominant_win_rate = dominant_wins / total if total > 0 else 0.5
    salience = abs(dominant_win_rate - 0.5) * 2.0 * min(total / 5.0, 1.0)

    values: dict = {
        "team_a_wins": a_wins,
        "team_b_wins": b_wins,
        "draws": draws,
        "total": total,
        "since_year": 2013,
    }
    display: dict[str, str] = {
        "team_a_wins": str(a_wins),
        "team_b_wins": str(b_wins),
        "draws": str(draws),
        "total": str(total),
        "since_year": "2013",
    }

    return [
        Fact(
            fact_id=fact_id(fixture.game_id, FactType.HEAD_TO_HEAD, f"{tid_a}:{tid_b}", values),
            fixture_id=fixture.game_id,
            fact_type=FactType.HEAD_TO_HEAD,
            as_of=fixture.kickoff,
            subjects=[
                EntityRef(kind="team", id=tid_a, name=name_a),
                EntityRef(kind="team", id=tid_b, name=name_b),
            ],
            text=text,
            values=values,
            display=display,
            qualifiers=["since 2013", "all competitions"],
            salience=round(salience, 4),
            source=SourceRef(
                table="games",
                filters={"team_a": tid_a, "team_b": tid_b},
                game_ids=h2h["game_id"].to_list(),
            ),
        )
    ]
