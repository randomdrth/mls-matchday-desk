"""
Generate evals/fixtures.json once from the local cache.

Run: uv run python evals/make_fixtures.py

Do not re-run after the file exists; the eval set must be stable (seed 42).
Outputs:
  eval  -- 20 regular-season 2026 fixtures where both teams have >= 8 prior 2026 games
  demo  -- 3 fixtures: the latest knockout_game + 2 from the eval set
"""

import json
from pathlib import Path

import polars as pl

from matchday.data.store import DataStore

REPO = Path(__file__).parent.parent
OUT = REPO / "evals" / "fixtures.json"


def _prior_game_counts(games_2026: pl.DataFrame) -> pl.DataFrame:
    """Return (game_id, team_id, prior_count) for every team appearance in 2026.

    prior_count = number of 2026 FullTime games the team played in strictly
    before this game's kickoff (across regular season and knockout).
    """
    home = games_2026.select(
        pl.col("game_id"), pl.col("home_team_id").alias("team_id"), pl.col("date_time_utc")
    )
    away = games_2026.select(
        pl.col("game_id"), pl.col("away_team_id").alias("team_id"), pl.col("date_time_utc")
    )
    tgd = pl.concat([home, away]).sort(["team_id", "date_time_utc"])
    # cumulative count per team, 1-indexed; prior = cumulative - 1
    tgd = tgd.with_columns((pl.cum_count("game_id").over("team_id") - 1).alias("prior_count"))
    return tgd.select(["game_id", "team_id", "prior_count"])


def main() -> None:
    if OUT.exists():
        print(f"{OUT} already exists. Delete it to regenerate.")
        return

    store = DataStore.from_parquet(REPO / "data")
    games = store.games

    # All 2026 FullTime games
    g2026 = games.filter((pl.col("season_name") == "2026") & (pl.col("status") == "FullTime"))
    prior = _prior_game_counts(g2026)

    # Regular-season candidates
    reg = g2026.filter(pl.col("knockout_game") == False)  # noqa: E712

    # Join home prior count
    reg = reg.join(
        prior.rename({"team_id": "home_team_id", "prior_count": "home_prior"}),
        on=["game_id", "home_team_id"],
        how="left",
    )
    # Join away prior count
    reg = reg.join(
        prior.rename({"team_id": "away_team_id", "prior_count": "away_prior"}),
        on=["game_id", "away_team_id"],
        how="left",
    )

    eligible = reg.filter((pl.col("home_prior") >= 8) & (pl.col("away_prior") >= 8))
    print(f"Eligible regular-season fixtures: {len(eligible)}")

    sampled = eligible.sample(20, seed=42).sort("date_time_utc")
    print(f"Sampled: {len(sampled)}")

    def row_to_dict(row: dict) -> dict:
        return {
            "game_id": row["game_id"],
            "home_team_id": row["home_team_id"],
            "away_team_id": row["away_team_id"],
            "kickoff": row["date_time_utc"].isoformat(),
            "season_name": row["season_name"],
            "knockout_game": bool(row["knockout_game"]),
        }

    eval_fixtures = [row_to_dict(r) for r in sampled.to_dicts()]

    # Demo: latest knockout game + first and last of eval set
    latest_ko = (
        g2026.filter(pl.col("knockout_game") == True)  # noqa: E712
        .sort("date_time_utc", descending=True)
        .to_dicts()[0]
    )
    demo_fixtures = [
        row_to_dict(latest_ko),
        eval_fixtures[0],
        eval_fixtures[-1],
    ]

    out = {"eval": eval_fixtures, "demo": demo_fixtures}
    OUT.write_text(json.dumps(out, indent=2))
    print(f"Wrote {OUT}")
    print(f"Eval: {len(eval_fixtures)} fixtures, Demo: {len(demo_fixtures)} fixtures")
    print(f"Latest knockout game: {latest_ko['game_id']} ({latest_ko['date_time_utc']})")


if __name__ == "__main__":
    main()
