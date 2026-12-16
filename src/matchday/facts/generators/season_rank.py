"""SEASON_RANK generator: points and goals rank among all MLS teams (regular season)."""

from __future__ import annotations

import polars as pl

from matchday.config import settings
from matchday.data.asof import get_games_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, ordinal, team_name


def _compute_standings(games: pl.DataFrame) -> pl.DataFrame:
    """Return standings table with wins/draws/losses/points/goals_for/goals_against/games_played."""
    home = games.select(
        pl.col("home_team_id").alias("team_id"),
        pl.col("home_score").alias("gf"),
        pl.col("away_score").alias("ga"),
        (pl.col("home_score") > pl.col("away_score")).cast(pl.Int32).alias("win"),
        (pl.col("home_score") == pl.col("away_score")).cast(pl.Int32).alias("draw"),
        (pl.col("home_score") < pl.col("away_score")).cast(pl.Int32).alias("loss"),
    )
    away = games.select(
        pl.col("away_team_id").alias("team_id"),
        pl.col("away_score").alias("gf"),
        pl.col("home_score").alias("ga"),
        (pl.col("away_score") > pl.col("home_score")).cast(pl.Int32).alias("win"),
        (pl.col("away_score") == pl.col("home_score")).cast(pl.Int32).alias("draw"),
        (pl.col("away_score") < pl.col("home_score")).cast(pl.Int32).alias("loss"),
    )
    all_rows = pl.concat([home, away])
    standings = (
        all_rows.group_by("team_id")
        .agg(
            pl.col("win").sum().alias("wins"),
            pl.col("draw").sum().alias("draws"),
            pl.col("loss").sum().alias("losses"),
            pl.col("gf").sum().alias("goals_for"),
            pl.col("ga").sum().alias("goals_against"),
            pl.len().alias("games_played"),
        )
        .with_columns(
            (pl.col("wins") * 3 + pl.col("draws")).alias("points"),
        )
        .with_columns(
            pl.col("points").rank(method="min", descending=True).cast(pl.Int32).alias("pts_rank"),
            pl.col("goals_for").rank(method="min", descending=True).cast(pl.Int32).alias("gf_rank"),
        )
    )
    return standings


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return SEASON_RANK facts for home and away teams.

    Uses regular-season games only. Returns [] if a team has no games.
    Ties share the same rank and text says 'tied for Nth'.
    """
    games_before = get_games_before(store, fixture.kickoff)
    reg = games_before.filter(
        (pl.col("knockout_game") == False) & (pl.col("season_name") == fixture.season_name)  # noqa: E712
    )

    if reg.is_empty():
        return []

    standings = _compute_standings(reg)
    n_teams = len(standings)
    if n_teams < 2:
        return []

    _league = settings.league_display_name
    facts: list[Fact] = []
    middle = (n_teams + 1) / 2.0
    half_range = (n_teams - 1) / 2.0

    for team_id in [fixture.home_team_id, fixture.away_team_id]:
        tname = team_name(store, team_id)
        row_df = standings.filter(pl.col("team_id") == team_id)
        if row_df.is_empty():
            continue
        row = row_df.to_dicts()[0]

        pts = int(row["points"])
        gf = int(row["goals_for"])
        ga = int(row["goals_against"])
        pts_rank = int(row["pts_rank"])
        games_played = int(row["games_played"])

        # Tied rank check
        tied = int(standings.filter(pl.col("points") == pts).height) > 1
        tied_str = "tied for " if tied else ""

        rank_str = ordinal(pts_rank)
        text = (
            f"{tname} is {tied_str}{rank_str} in {_league} with {pts} points "
            f"({gf} goals scored, {ga} conceded) through {games_played} regular-season matches."
        )

        salience = abs(pts_rank - middle) / half_range if half_range > 0 else 0.0

        values: dict = {
            "pts_rank": pts_rank,
            "points": pts,
            "goals_for": gf,
            "goals_against": ga,
            "games_played": games_played,
            "n_teams": n_teams,
        }
        display: dict[str, str] = {
            "rank": f"{tied_str}{rank_str}",
            "points": str(pts),
            "goals_for": str(gf),
            "goals_against": str(ga),
            "games_played": str(games_played),
            "season_year": str(fixture.season_name),
        }

        facts.append(
            Fact(
                fact_id=fact_id(fixture.game_id, FactType.SEASON_RANK, team_id, values),
                fixture_id=fixture.game_id,
                fact_type=FactType.SEASON_RANK,
                as_of=fixture.kickoff,
                subjects=[EntityRef(kind="team", id=team_id, name=tname)],
                text=text,
                values=values,
                display=display,
                qualifiers=[f"{fixture.season_name} season", "regular season", _league],
                salience=round(salience, 4),
                source=SourceRef(
                    table="games",
                    filters={"season": fixture.season_name, "knockout_game": False},
                    game_ids=reg.filter(
                        (pl.col("home_team_id") == team_id) | (pl.col("away_team_id") == team_id)
                    )["game_id"].to_list(),
                ),
            )
        )

    return facts
