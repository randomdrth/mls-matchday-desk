from __future__ import annotations

from datetime import datetime

import polars as pl

from matchday.data.models import Fixture
from matchday.data.store import DataStore


def _require_aware(as_of: datetime) -> None:
    """Raise ValueError if as_of is naive (no timezone)."""
    if as_of.tzinfo is None or as_of.tzinfo.utcoffset(as_of) is None:
        raise ValueError(f"as_of must be timezone-aware (UTC). Got naive datetime: {as_of!r}")


def get_games_before(store: DataStore, as_of: datetime) -> pl.DataFrame:
    """Return all FullTime games with kickoff strictly before as_of."""
    _require_aware(as_of)
    return store.games.filter((pl.col("status") == "FullTime") & (pl.col("date_time_utc") < as_of))


def get_team_xg_before(store: DataStore, team_id: str, as_of: datetime) -> pl.DataFrame:
    """Return per-game xG rows for team_id strictly before as_of.

    team_id is the team that played in that game (from the stat row, not a lookup).
    This correctly handles traded players and mid-season team changes.
    """
    _require_aware(as_of)
    return store.team_xg.filter((pl.col("team_id") == team_id) & (pl.col("date_time_utc") < as_of))


def get_team_player_xg_before(store: DataStore, team_id: str, as_of: datetime) -> pl.DataFrame:
    """Return per-game player xG rows for all players who played for team_id, strictly before as_of.

    team_id is taken from the stat row (the team the player was with for each game),
    correctly tracking mid-season transfers (DATA_NOTES.md).
    """
    _require_aware(as_of)
    return store.player_xg.filter(
        (pl.col("team_id") == team_id) & (pl.col("date_time_utc") < as_of)
    )


def get_player_xg_before(store: DataStore, player_id: str, as_of: datetime) -> pl.DataFrame:
    """Return per-game xG rows for player_id strictly before as_of.

    team_id on each row is the team the player was with for that game,
    not their current team (DATA_NOTES.md Q3).
    """
    _require_aware(as_of)
    return store.player_xg.filter(
        (pl.col("player_id") == player_id) & (pl.col("date_time_utc") < as_of)
    )


def get_fixture(store: DataStore, game_id: str) -> Fixture:
    """Return Fixture for game_id. Raises KeyError if not found."""
    rows = store.games.filter(pl.col("game_id") == game_id)
    if rows.is_empty():
        raise KeyError(f"game_id not found: {game_id!r}")
    row = rows.to_dicts()[0]
    return Fixture(
        game_id=row["game_id"],
        home_team_id=row["home_team_id"],
        away_team_id=row["away_team_id"],
        kickoff=row["date_time_utc"],
        season_name=row["season_name"],
        knockout_game=bool(row["knockout_game"]),
    )
