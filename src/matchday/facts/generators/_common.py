"""Shared helpers for fact generators."""

from __future__ import annotations

import hashlib
import json

import polars as pl

from matchday.data.store import DataStore


def team_name(store: DataStore, team_id: str) -> str:
    rows = store.teams.filter(pl.col("team_id") == team_id)
    if rows.is_empty():
        return team_id
    return str(rows["team_name"][0])


def player_name(store: DataStore, player_id: str) -> str:
    rows = store.players.filter(pl.col("player_id") == player_id)
    if rows.is_empty():
        return player_id
    return str(rows["player_name"][0])


def team_perspective(games: pl.DataFrame, team_id: str) -> pl.DataFrame:
    """Return all games for team_id with goals_for/goals_against/is_home columns.

    Columns kept: game_id, date_time_utc, goals_for, goals_against,
                  is_home, season_name, knockout_game.
    Games are sorted by date_time_utc ascending.
    """
    cols = [
        "game_id",
        "date_time_utc",
        "goals_for",
        "goals_against",
        "is_home",
        "season_name",
        "knockout_game",
    ]
    home = games.filter(pl.col("home_team_id") == team_id).with_columns(
        pl.col("home_score").alias("goals_for"),
        pl.col("away_score").alias("goals_against"),
        pl.lit(True).alias("is_home"),
    )
    away = games.filter(pl.col("away_team_id") == team_id).with_columns(
        pl.col("away_score").alias("goals_for"),
        pl.col("home_score").alias("goals_against"),
        pl.lit(False).alias("is_home"),
    )
    return pl.concat([home.select(cols), away.select(cols)]).sort("date_time_utc")


def ordinal(n: int) -> str:
    """Return ordinal string: 1 -> '1st', 3 -> '3rd', 11 -> '11th'."""
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    suffixes = {1: "st", 2: "nd", 3: "rd"}
    return f"{n}{suffixes.get(n % 10, 'th')}"


def pluralize(n: int, singular: str, plural: str) -> str:
    """Return '1 win' or '2 wins' depending on n."""
    return f"{n} {singular if n == 1 else plural}"


def fact_id(fixture_id: str, fact_type: str, subject_id: str, values: dict) -> str:
    """Stable fact_id: hash of sorted values dict."""
    h = hashlib.md5(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()[:8]
    return f"{fixture_id}:{fact_type}:{subject_id}:{h}"
