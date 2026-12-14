from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import polars as pl


def _parse_date_col(df: pl.DataFrame) -> pl.DataFrame:
    """Ensure date_time_utc is Datetime(UTC). Handles string, naive, or already-aware columns."""
    if "date_time_utc" not in df.columns:
        return df
    dtype = df["date_time_utc"].dtype
    # Already UTC-aware
    if isinstance(dtype, pl.Datetime) and dtype.time_zone == "UTC":
        return df
    # Naive datetime (e.g. read from Parquet written without tz)
    if isinstance(dtype, pl.Datetime):
        return df.with_columns(pl.col("date_time_utc").dt.replace_time_zone("UTC"))
    # Null dtype: empty DataFrame passed without explicit schema
    if dtype == pl.Null:
        return df.with_columns(pl.col("date_time_utc").cast(pl.Datetime("us", "UTC")))
    # String with " UTC" suffix (e.g. synthetic test data)
    return df.with_columns(
        pl.col("date_time_utc")
        .str.to_datetime("%Y-%m-%d %H:%M:%S UTC", strict=False)
        .dt.replace_time_zone("UTC")
    )


@dataclass
class DataStore:
    """In-memory cache of all MLS data tables. No module-level singletons."""

    games: pl.DataFrame
    teams: pl.DataFrame
    players: pl.DataFrame
    team_xg: pl.DataFrame  # team_xgoals_by_game, with date_time_utc
    player_xg: pl.DataFrame  # player_xgoals_by_game, with date_time_utc

    @classmethod
    def from_parquet(cls, data_dir: Path | str) -> DataStore:
        d = Path(data_dir)
        return cls(
            games=_parse_date_col(pl.read_parquet(d / "games.parquet")),
            teams=pl.read_parquet(d / "teams.parquet"),
            players=pl.read_parquet(d / "players.parquet"),
            team_xg=_parse_date_col(pl.read_parquet(d / "team_xgoals_by_game.parquet")),
            player_xg=_parse_date_col(pl.read_parquet(d / "player_xgoals_by_game.parquet")),
        )

    @classmethod
    def from_frames(
        cls,
        games: pl.DataFrame,
        teams: pl.DataFrame,
        players: pl.DataFrame,
        team_xg: pl.DataFrame,
        player_xg: pl.DataFrame,
    ) -> DataStore:
        return cls(
            games=_parse_date_col(games),
            teams=teams,
            players=players,
            team_xg=_parse_date_col(team_xg),
            player_xg=_parse_date_col(player_xg),
        )
