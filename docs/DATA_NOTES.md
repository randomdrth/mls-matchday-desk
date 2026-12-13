# Data Notes

Findings from the step 1 data gate (SPEC.md 5.3).
Inspected: 2026-12-13. `itscalledsoccer==2.4.1`, `polars==2.2.0`.
Calls run via `scripts/inspect_asa.py` (deleted after inspection).

---

## Signatures

All stat methods (`get_team_xgoals`, `get_player_xgoals`, `get_team_goals_added`,
`get_player_goals_added`) take `(leagues, **kwargs)`. Valid kwargs are documented in
the method docstrings. Key kwargs for our use:

| kwarg | type | notes |
|---|---|---|
| `season_name` | str or list | year string, e.g. `"2026"` |
| `split_by_games` | bool | group by game; not supported on `get_team_goals_added` |
| `split_by_seasons` | bool | group by season |
| `home_only` / `away_only` | bool | team xgoals only |

`get_games`, `get_teams`, `get_players` have explicit typed signatures (see below).
**Important:** these use `season_name=`, not `seasons=`.

---

## Q1: Do get_team_xgoals and get_player_xgoals support per-game splits?

**Yes**, both support `split_by_games=True`. Calls and results:

```python
asa.get_team_xgoals(leagues="mls", season_name="2026", split_by_games=True)
# shape: (1074, 13)   # 537 games x 2 teams
# columns: shots_for, xgoals_for, team_id, game_id, goal_difference_minus_xgoal_difference,
#          xpoints, xgoal_difference, goals_against, shots_against, points,
#          xgoals_against, goals_for, goal_difference
# Has game_id: YES
# Has date_time_utc: NO  <-- must join to get_games on game_id
# Has home/away indicator: NO  <-- must join to get_games on game_id
```

```python
asa.get_player_xgoals(leagues="mls", season_name="2026", split_by_games=True)
# shape: (10000, 19)  # NOTE: 10000-row API cap -- fetch per season separately
# columns: primary_assists, goals_minus_xgoals, shots, xgoals_plus_xassists, goals,
#          points_added, team_id, xplace, xgoals, player_id, minutes_played, game_id,
#          general_position, xpoints_added, key_passes, primary_assists_minus_xassists,
#          goals_plus_primary_assists, xassists, shots_on_target
# Has game_id: YES
# Has date_time_utc: NO  <-- must join to get_games on game_id
# Has goals: YES (column `goals`)
```

Aggregated (no split) also works; adds `count_games` and removes `game_id`.

---

## Q2: Are player goals per game available?

**Yes.** `get_player_xgoals(split_by_games=True)` includes a `goals` (int) column.
In the aggregated result the goal-related columns are:
`goals`, `goals_minus_xgoals`, `goals_plus_primary_assists`, `xgoals_plus_xassists`.
Note: `xgoals` and `xplace` dtype is `object` in some rows (mixed null representation);
cast to `Float64` with null-fill in the data layer.

---

## Q3: Is goals added available per game?

**Team goals added per game: NO.**

```python
asa.get_team_goals_added(leagues="mls", season_name="2026", split_by_games=True)
# 500 Server Error: Internal Server Error
# url: https://app.americansocceranalysis.com/api/v1/mls/teams/goals-added?season_name=2026&split_by_games=True
```

Team goals added is available per season only (shape 30x3 for 2026, one row per team).

**Player goals added per game: YES** (via `split_by_games=True`).

**Decision: goals added is not cached and not used.**
No fact type in the current build plan (SPEC.md 6.2) requires goals added.
`XG_DELTA` uses `goals_for`/`goals_against` from `get_team_xgoals`. `PLAYER_SCORING`
uses `goals` from `get_player_xgoals`. `get_team_goals_added` and `get_player_goals_added`
are not fetched. If a future fact type needs g+, revisit this decision.

---

## Q4: get_games columns and completed-match marker

```python
asa.get_games(leagues="mls", season_name="2026")
# shape: (537, 20)
# columns: stadium_id, expanded_minutes, home_score, attendance, date_time_utc,
#          referee_id, home_team_id, home_manager_id, knockout_game, last_updated_utc,
#          game_id, matchday, penalties, season_name, status, away_penalties,
#          away_score, home_penalties, away_manager_id, away_team_id
```

Sample rows (3 of 537, matchday 40-41):
```
game_id     home_team_id  away_team_id  home_score  away_score  status    knockout_game  date_time_utc
XVqKnng050  lgpMOvnQzy    wvq9B9wQWn    2           0           FullTime  True           ...
9vQ2PPLm5K  19vQ2095K6    NPqxKXZ59d    2           0           FullTime  True           ...
NWMW11YZql  lgpMOvnQzy    0KPqjA456v    4           2           FullTime  True           ...
```

**Completed match marker:** `status == "FullTime"`. All 537 2026 games in the cache
returned `status == "FullTime"` -- no in-progress or future games are included.

**As-of filtering:** `date_time_utc` is a string in `"YYYY-MM-DD HH:MM:SS UTC"` format.
Parse with `datetime.strptime` or polars `str.to_datetime`. Filter `date_time_utc < kickoff`
in `src/matchday/data/asof.py`.

**home/away detection in per-game stat rows:**
Per-game rows from stat methods only have `team_id` and `game_id`. To determine home vs away,
join to `get_games` on `game_id`: `team_id == home_team_id` means home, else away.

**knockout_game:** boolean. `True` for playoff/cup games. Use to label facts
(e.g. "in MLS Cup play") and to filter for regular-season-only records when needed.

---

## Q5: Name fields for entity resolution

**Teams** (`get_teams(leagues="mls")`, shape 31x5):

```python
# columns: team_id, team_short_name, team_name, team_abbreviation, competition
# example row:
# team_id="0KPqjA456v", team_short_name="San Jose", team_name="San Jose Earthquakes",
# team_abbreviation="SJE", competition="mls"
```

31 rows covers current and historical teams (Chivas USA present in results).
Entity resolution lexicon uses `team_name` (full), `team_short_name` (city), and
`team_abbreviation` (3-letter). All three must be in the alias map.

**Players** (`get_players(leagues="mls")`, shape 3641x13):

```python
# columns: player_id, player_name, birth_date, primary_broad_position,
#          secondary_broad_position, primary_general_position,
#          secondary_general_position, height_ft, height_in, weight_lb,
#          nationality, season_name, competition
# season_name column is a list of seasons the player appeared in
# example: player_name="Luis Garcia", player_id="0Oq60APM6D"
```

3641 rows covers all MLS players since 2013. Entity resolution uses `player_name`.
No abbreviations. For disambiguation, use `team_id` context from stats tables.

---

## Decision: as-of strategy for per-game facts

Per SPEC.md 5.3 decision rule (per-game branch applies):

- **Team xG per game:** AVAILABLE. Use `get_team_xgoals(split_by_games=True)` and join
  `date_time_utc` and home/away info from `get_games` on `game_id`. Filter
  `date_time_utc < kickoff` in `asof.py`. Fetch for 2025 and 2026.
- **Player goals per game:** AVAILABLE. Use `get_player_xgoals(split_by_games=True)`.
  Same join pattern. Fetch per team per season to avoid 10k-row cap (see below).
  Fetch for 2025 and 2026.
- **Goals added:** NOT CACHED. No current fact type requires it (see Q3 above).

---

## 537 vs 535 games in 2026

SPEC.md section 5.1 states "535 games in 2026" as verified Dec 11, 2026.
The cache fetched on Dec 13, 2026 returns 537 rows, all `status == "FullTime"`,
no duplicate `game_id` values, date range 2026-02-21 to 2026-12-13.

Explanation: 2 games dated Dec 12-13, all FullTime, were added between the SPEC.md
note date and the first cache fetch. No discrepancy in the data;
the row count will continue to increase if more games are played.
Validation in `build_cache.py` checks against the live `get_games` count, not a
hardcoded number.

## API row limit and per-team player fetch strategy

Per-game player tables returned exactly 10000 rows for `season_name="2026"` without
a team filter. The 2026 season has 537 games; at ~20 player-game rows per team side
that is ~21,480 expected rows -- well above 10000. The API silently truncates.

**Strategy in `build_cache.py`:** fetch `get_player_xgoals(split_by_games=True,
team_ids=team_id, season_name=season)` for each team separately (confirmed:
`team_ids` is a supported kwarg). Each team has ~37-39 games x ~20 players = ~760 rows,
safely under the cap. **Any single call that returns exactly 10000 rows raises an error
and aborts the build.** The 2026 season has 30 unique team_ids (confirmed from games table).

---

## Mismatch direction: player goals vs team score

Investigated 2026-12-13 from cached data (`data/player_xgoals_by_game.parquet`,
`data/games.parquet`). All 98 mismatches are `player_sum < actual_score`:

| Direction | Count | Explanation |
|---|---|---|
| player_sum < actual (own goals) | 98 | Expected. Own goals appear in opponent's score but not in any player's goals tally. |
| player_sum > actual (data problem) | 0 | None found. |

No data-integrity issues. The 4.5% mismatch rate (98 / 2154 team-game rows) reflects
own-goal frequency across 2025+2026 regular season and playoffs.

---

## team_id in per-game rows is game-team, not current team

Confirmed from cached data. 37 players appear under more than one `team_id` in 2026
per-game rows. The `team_id` changes chronologically at the transfer date, confirming
it reflects the team the player was actually playing for in each game.

Evidence -- David Ruiz (player_id `Pk5L6rDPQO`):

```
game_id     date_time_utc         team_id      (team)
OlMlWz70QL  2026-03-14 23:30      zeQZkL1MKw   Inter Miami CF
...9 more rows with zeQZkL1MKw (Inter Miami)...
gjMNWr735K  2026-09-06 00:30      a2lqRX2Mr0   New York Red Bulls
...3 more rows with a2lqRX2Mr0 (Red Bulls)...
```

Ruiz was with Inter Miami through late August 2026, then with New York Red Bulls from
September 2026. The per-game rows track the transfer correctly. The data layer must
use `team_id` from the stat row (not from a player-team lookup) when computing
team-scoped facts.

---

## Polars notes

- `polars==2.2.0`: use `.to_list()` not `.tolist()`. Use `pl.Config(tbl_rows=n)` for display.
- Some numeric columns return dtype `object` (mixed Python objects from the API).
  Cast to `Float64`/`Int64` with `pl.col(c).cast(pl.Float64, strict=False)` in the data layer.
- `date_time_utc` is a string; parse explicitly in the as-of filter.
- Goals-added `data` column is `list[struct[N]]`; Parquet supports this natively.
