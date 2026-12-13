"""
Fetch MLS data from the American Soccer Analysis API and write Parquet to data/.

This is the ONLY script that calls the ASA API. Everything else reads data/.

Tables written:
  data/games.parquet               -- all MLS games, all seasons
  data/teams.parquet               -- all MLS teams
  data/players.parquet             -- all MLS players
  data/team_xgoals_by_game.parquet -- per-game team xG, 2025+2026, with date_time_utc
  data/player_xgoals_by_game.parquet -- per-game player xG, 2025+2026, with date_time_utc

Run: uv run python scripts/build_cache.py
"""

import json
import sys
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import polars as pl
from itscalledsoccer.client import AmericanSoccerAnalysis

DATA_DIR = Path(__file__).parent.parent / "data"
STAT_SEASONS = ["2025", "2026"]
API_ROW_CAP = 10_000  # Fail if any single call returns this many rows


def _guard_cap(df: pl.DataFrame, label: str) -> None:
    if len(df) == API_ROW_CAP:
        raise RuntimeError(
            f"[CAP] {label} returned exactly {API_ROW_CAP} rows -- "
            "likely silent truncation. Narrow the query and retry."
        )


def fetch_games(asa: AmericanSoccerAnalysis) -> pl.DataFrame:
    print("  Fetching games (all seasons)...")
    df = asa.get_games(leagues="mls")
    _guard_cap(df, "get_games all seasons")
    # Parse date string to datetime
    df = df.with_columns(
        pl.col("date_time_utc")
        .str.to_datetime("%Y-%m-%d %H:%M:%S UTC", strict=False)
        .alias("date_time_utc")
    )
    print(f"    {len(df)} rows, {df['game_id'].n_unique()} unique games")
    return df


def fetch_teams(asa: AmericanSoccerAnalysis) -> pl.DataFrame:
    print("  Fetching teams...")
    df = asa.get_teams(leagues="mls")
    _guard_cap(df, "get_teams")
    print(f"    {len(df)} rows")
    return df


def fetch_players(asa: AmericanSoccerAnalysis) -> pl.DataFrame:
    print("  Fetching players...")
    df = asa.get_players(leagues="mls")
    _guard_cap(df, "get_players")
    print(f"    {len(df)} rows")
    return df


def _game_lookup(games: pl.DataFrame) -> pl.DataFrame:
    """Return a slim games table for joining: game_id, date_time_utc, home_team_id, away_team_id."""
    return games.select(["game_id", "date_time_utc", "home_team_id", "away_team_id"])


def _cast_object_cols(df: pl.DataFrame) -> pl.DataFrame:
    """Cast all Object-typed columns to Float64 or Utf8 depending on first non-null value.

    Polars cannot direct-cast Object dtype; we go via Python list.
    Numeric objects -> Float64. Collection/other objects -> JSON string (Utf8).
    """
    obj_cols = [c for c in df.columns if df[c].dtype == pl.Object]
    if not obj_cols:
        return df
    replacements = []
    for col_name in obj_cols:
        values = df[col_name].to_list()
        # Detect type from first non-None value
        first = next((v for v in values if v is not None), None)
        if isinstance(first, (int, float)):
            series = pl.Series(
                col_name,
                [float(v) if v is not None else None for v in values],
                dtype=pl.Float64,
            )
        else:
            # Serialize collections (sets, lists, dicts) to JSON strings
            def _serialize(v: object) -> str | None:
                if v is None:
                    return None
                return json.dumps(sorted(v) if isinstance(v, (set, frozenset)) else v)

            series = pl.Series(col_name, [_serialize(v) for v in values], dtype=pl.Utf8)
        replacements.append(series.alias(col_name))
    return df.with_columns(replacements)


def fetch_team_xgoals_by_game(asa: AmericanSoccerAnalysis, games: pl.DataFrame) -> pl.DataFrame:
    lookup = _game_lookup(games)
    frames = []
    for season in STAT_SEASONS:
        print(f"  Fetching team_xgoals by game, season {season}...")
        df = asa.get_team_xgoals(leagues="mls", season_name=season, split_by_games=True)
        _guard_cap(df, f"team_xgoals season={season}")
        df = _cast_object_cols(df)
        df = df.with_columns(pl.lit(season).alias("season_name"))
        df = df.join(lookup, on="game_id", how="left")
        df = df.with_columns((pl.col("team_id") == pl.col("home_team_id")).alias("is_home"))
        expected_rows = 2 * len(
            games.filter((pl.col("status") == "FullTime") & (pl.col("season_name") == season))
        )
        if len(df) != expected_rows:
            print(f"    WARNING: expected {expected_rows} rows (2 x FullTime games), got {len(df)}")
        else:
            print(f"    {len(df)} rows -- matches 2 x {expected_rows // 2} FullTime games")
        frames.append(df)
    return pl.concat(frames)


def fetch_player_xgoals_by_game(asa: AmericanSoccerAnalysis, games: pl.DataFrame) -> pl.DataFrame:
    lookup = _game_lookup(games)
    all_frames = []
    for season in STAT_SEASONS:
        season_games = games.filter(
            (pl.col("status") == "FullTime") & (pl.col("season_name") == season)
        )
        team_ids = sorted(
            set(season_games["home_team_id"].to_list())
            | set(season_games["away_team_id"].to_list())
        )
        print(f"  Fetching player_xgoals by game, season {season}: {len(team_ids)} teams...")
        season_frames = []
        for team_id in team_ids:
            df = asa.get_player_xgoals(
                leagues="mls",
                season_name=season,
                split_by_games=True,
                team_ids=team_id,
            )
            _guard_cap(df, f"player_xgoals season={season} team={team_id}")
            season_frames.append(df)
        season_df = pl.concat([_cast_object_cols(f) for f in season_frames])
        season_df = season_df.with_columns(pl.lit(season).alias("season_name"))
        season_df = season_df.join(lookup, on="game_id", how="left")
        print(f"    {len(season_df)} rows for {season}")
        all_frames.append(season_df)
    return pl.concat(all_frames)


def validate(
    games: pl.DataFrame,
    team_xg: pl.DataFrame,
    player_xg: pl.DataFrame,
) -> dict:
    results: dict = {}

    # (a) Team xG rows == 2 x FullTime games per season
    season_checks = {}
    for season in STAT_SEASONS:
        ft_games = len(
            games.filter((pl.col("status") == "FullTime") & (pl.col("season_name") == season))
        )
        txg_rows = len(team_xg.filter(pl.col("season_name") == season))
        expected = 2 * ft_games
        season_checks[season] = {
            "fulltime_games": ft_games,
            "expected_team_xg_rows": expected,
            "actual_team_xg_rows": txg_rows,
            "ok": txg_rows == expected,
        }
    results["team_xg_row_check"] = season_checks

    # (b) No duplicate (game_id, player_id) in player xG
    total_rows = len(player_xg)
    unique_pairs = player_xg.select(["game_id", "player_id"]).n_unique()
    results["player_xg_duplicates"] = {
        "total_rows": total_rows,
        "unique_game_player_pairs": unique_pairs,
        "duplicates": total_rows - unique_pairs,
        "ok": total_rows == unique_pairs,
    }

    # (c) Player goals vs team score (mismatch rate; own goals cause legitimate mismatches)
    # Aggregate player goals per (game_id, team_id)
    player_team_goals = player_xg.group_by(["game_id", "team_id"]).agg(
        pl.col("goals").sum().alias("player_goal_sum")
    )
    # Join game scores
    game_scores = games.select(
        ["game_id", "home_team_id", "away_team_id", "home_score", "away_score"]
    )
    # Melt scores to long form: one row per (game_id, team_id, actual_score)
    home = game_scores.select(
        pl.col("game_id"),
        pl.col("home_team_id").alias("team_id"),
        pl.col("home_score").alias("actual_score"),
    )
    away = game_scores.select(
        pl.col("game_id"),
        pl.col("away_team_id").alias("team_id"),
        pl.col("away_score").alias("actual_score"),
    )
    team_scores_long = pl.concat([home, away])
    # Restrict to seasons we have player data for
    scored_games = set(player_xg["game_id"].to_list())
    team_scores_long = team_scores_long.filter(pl.col("game_id").is_in(scored_games))
    comparison = team_scores_long.join(player_team_goals, on=["game_id", "team_id"], how="left")
    comparison = comparison.with_columns(pl.col("player_goal_sum").fill_null(0))
    mismatch = comparison.filter(pl.col("player_goal_sum") != pl.col("actual_score"))
    total_team_games = len(comparison)
    mismatch_count = len(mismatch)
    mismatch_rate = mismatch_count / total_team_games if total_team_games > 0 else 0.0
    results["player_vs_team_goals"] = {
        "total_team_game_rows": total_team_games,
        "mismatch_count": mismatch_count,
        "mismatch_rate": round(mismatch_rate, 4),
        "note": "mismatches expected due to own goals not attributed to scorer's team",
    }

    return results


def build_manifest(
    tables: dict[str, pl.DataFrame],
    validation: dict,
) -> dict:
    return {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "itscalledsoccer_version": version("itscalledsoccer"),
        "stat_seasons": STAT_SEASONS,
        "row_counts": {name: len(df) for name, df in tables.items()},
        "validation": validation,
    }


def main() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    asa = AmericanSoccerAnalysis()

    print("Fetching base tables...")
    games = fetch_games(asa)
    teams = fetch_teams(asa)
    players = fetch_players(asa)

    print("\nFetching per-game stat tables...")
    team_xg = fetch_team_xgoals_by_game(asa, games)
    player_xg = fetch_player_xgoals_by_game(asa, games)

    print("\nRunning validation...")
    validation = validate(games, team_xg, player_xg)

    # Report validation results
    for season, check in validation["team_xg_row_check"].items():
        status = "OK" if check["ok"] else "FAIL"
        print(
            f"  [{status}] team_xg {season}: "
            f"{check['actual_team_xg_rows']} rows, expected {check['expected_team_xg_rows']}"
        )
    dup_check = validation["player_xg_duplicates"]
    dup_status = "OK" if dup_check["ok"] else "FAIL"
    print(f"  [{dup_status}] player_xg duplicates: {dup_check['duplicates']}")
    goal_check = validation["player_vs_team_goals"]
    print(
        f"  [INFO] player vs team goals mismatch: "
        f"{goal_check['mismatch_count']}/{goal_check['total_team_game_rows']} "
        f"({goal_check['mismatch_rate']:.1%})"
    )

    any_fail = (
        not all(check["ok"] for check in validation["team_xg_row_check"].values())
        or not validation["player_xg_duplicates"]["ok"]
    )
    if any_fail:
        print("\nValidation FAILED. Data not written.")
        sys.exit(1)

    print("\nWriting Parquet files...")
    tables = {
        "games": _cast_object_cols(games),
        "teams": _cast_object_cols(teams),
        "players": _cast_object_cols(players),
        "team_xgoals_by_game": team_xg,
        "player_xgoals_by_game": player_xg,
    }
    for name, df in tables.items():
        path = DATA_DIR / f"{name}.parquet"
        df.write_parquet(path)
        print(f"  Wrote {path.name}: {len(df)} rows")

    manifest = build_manifest(tables, validation)
    manifest_path = DATA_DIR / "_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2))
    print(f"  Wrote {manifest_path.name}")

    print("\nDone.")


if __name__ == "__main__":
    main()
