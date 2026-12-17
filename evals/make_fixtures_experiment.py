"""
Generate evals/fixtures_experiment.json once from the local cache.

Run: uv run python evals/make_fixtures_experiment.py

Do not re-run after the file exists; the experiment set must be stable (seed 44).
Outputs:
  experiment -- 20 regular-season 2026 fixtures where both teams have >= 8 prior
                2026 games, excluding every game_id in fixtures.json (which holds
                the 9c smoke-test fixtures) and fixtures_heldout.json.
"""

import json
import sys
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).parent.parent))

from evals.make_fixtures_heldout import _prior_game_counts
from matchday.data.store import DataStore

REPO = Path(__file__).parent.parent
OUT = REPO / "evals" / "fixtures_experiment.json"
USED = [REPO / "evals" / "fixtures.json", REPO / "evals" / "fixtures_heldout.json"]


def main() -> None:
    if OUT.exists():
        print(f"{OUT} already exists. Delete it to regenerate.")
        return

    used = {fx["game_id"] for p in USED for s in json.loads(p.read_text()).values() for fx in s}

    games = DataStore.from_parquet(REPO / "data").games
    g2026 = games.filter((pl.col("season_name") == "2026") & (pl.col("status") == "FullTime"))
    prior = _prior_game_counts(g2026)
    eligible = g2026.filter(~pl.col("knockout_game"))
    for side in ("home", "away"):
        eligible = eligible.join(
            prior.rename({"team_id": f"{side}_team_id", "prior_count": f"{side}_prior"}),
            on=["game_id", f"{side}_team_id"],
            how="left",
        )
    eligible = eligible.filter((pl.col("home_prior") >= 8) & (pl.col("away_prior") >= 8))
    unused = eligible.filter(~pl.col("game_id").is_in(list(used)))
    print(f"Eligible: {len(eligible)}. After excluding {len(used)} used: {len(unused)}")

    fixtures = [
        {
            "game_id": row["game_id"],
            "home_team_id": row["home_team_id"],
            "away_team_id": row["away_team_id"],
            "kickoff": row["date_time_utc"].isoformat(),
            "season_name": row["season_name"],
            "knockout_game": bool(row["knockout_game"]),
        }
        for row in unused.sample(20, seed=44).sort("date_time_utc").to_dicts()
    ]
    OUT.write_text(json.dumps({"experiment": fixtures}, indent=2) + "\n")
    print(f"Wrote {OUT}: {len(fixtures)} fixtures")


if __name__ == "__main__":
    main()
