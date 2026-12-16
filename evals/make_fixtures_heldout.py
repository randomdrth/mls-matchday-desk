"""
Generate evals/fixtures_heldout.json once from the local cache.

Run: uv run python evals/make_fixtures_heldout.py

Do not re-run after the file exists; the held-out set must be stable (seed 43).
Outputs:
  heldout -- 10 regular-season 2026 fixtures where both teams have >= 8 prior
             2026 games, excluding all game_ids already in fixtures.json.
"""

import json
from pathlib import Path

import polars as pl

from matchday.data.store import DataStore

REPO = Path(__file__).parent.parent
OUT = REPO / "evals" / "fixtures_heldout.json"
DEV = REPO / "evals" / "fixtures.json"


def _prior_game_counts(games_2026: pl.DataFrame) -> pl.DataFrame:
    """Return (game_id, team_id, prior_count) for every team appearance in 2026."""
    home = games_2026.select(
        pl.col("game_id"), pl.col("home_team_id").alias("team_id"), pl.col("date_time_utc")
    )
    away = games_2026.select(
        pl.col("game_id"), pl.col("away_team_id").alias("team_id"), pl.col("date_time_utc")
    )
    tgd = pl.concat([home, away]).sort(["team_id", "date_time_utc"])
    tgd = tgd.with_columns((pl.cum_count("game_id").over("team_id") - 1).alias("prior_count"))
    return tgd.select(["game_id", "team_id", "prior_count"])


def main() -> None:
    if OUT.exists():
        print(f"{OUT} already exists. Delete it to regenerate.")
        return

    dev_ids: set[str] = set()
    if DEV.exists():
        dev_data = json.loads(DEV.read_text())
        for section in dev_data.values():
            for fx in section:
                dev_ids.add(fx["game_id"])
    print(f"Excluding {len(dev_ids)} game_ids already in fixtures.json")

    store = DataStore.from_parquet(REPO / "data")
    games = store.games

    g2026 = games.filter((pl.col("season_name") == "2026") & (pl.col("status") == "FullTime"))
    prior = _prior_game_counts(g2026)

    reg = g2026.filter(pl.col("knockout_game") == False)  # noqa: E712

    reg = reg.join(
        prior.rename({"team_id": "home_team_id", "prior_count": "home_prior"}),
        on=["game_id", "home_team_id"],
        how="left",
    )
    reg = reg.join(
        prior.rename({"team_id": "away_team_id", "prior_count": "away_prior"}),
        on=["game_id", "away_team_id"],
        how="left",
    )

    eligible = reg.filter((pl.col("home_prior") >= 8) & (pl.col("away_prior") >= 8))
    print(f"Eligible regular-season fixtures: {len(eligible)}")

    # Exclude dev set
    eligible = eligible.filter(~pl.col("game_id").is_in(list(dev_ids)))
    print(f"After excluding dev fixtures: {len(eligible)}")

    sampled = eligible.sample(10, seed=43).sort("date_time_utc")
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

    heldout_fixtures = [row_to_dict(r) for r in sampled.to_dicts()]
    OUT.write_text(json.dumps({"heldout": heldout_fixtures}, indent=2))
    print(f"Wrote {OUT}")
    for fx in heldout_fixtures:
        print(
            f"  {fx['game_id']}  {fx['kickoff'][:10]}  {fx['home_team_id']} vs {fx['away_team_id']}"
        )


if __name__ == "__main__":
    main()
