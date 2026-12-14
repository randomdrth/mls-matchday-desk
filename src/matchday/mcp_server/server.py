"""MCP server for MLS Matchday Desk (stdio transport, FastMCP).

Each tool delegates to a pure helper function that takes an explicit DataStore
argument so it can be called in tests without starting the MCP protocol.

Logging goes to stderr only; stdout is reserved for the MCP protocol.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import Literal

import polars as pl
from mcp.server.fastmcp import FastMCP

from matchday.config import settings
from matchday.data.asof import get_games_before, get_player_xg_before
from matchday.data.entities import resolve_entity as _resolve_entity_core
from matchday.data.store import DataStore
from matchday.index.retriever import SalienceRetriever
from matchday.mcp_server.schemas import (
    CandidateOut,
    FactOut,
    FixtureOut,
    GameResult,
    H2HMeeting,
    HeadToHeadOutput,
    ListFixturesOutput,
    PlayerStatsOutput,
    ResolveEntityOutput,
    SearchStorylinesOutput,
    SubjectOut,
    TeamFormOutput,
    TeamSeasonStatsOutput,
    ToolError,
)

# ---------------------------------------------------------------------------
# Global state (initialised in main(), replaced in tests)
# ---------------------------------------------------------------------------

_store: DataStore | None = None
_retriever: SalienceRetriever | None = None

mcp = FastMCP("MLS Matchday Desk")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _parse_as_of(as_of_str: str) -> datetime | ToolError:
    """Parse an ISO 8601 as_of string.  Returns ToolError if naive or malformed."""
    try:
        dt = datetime.fromisoformat(as_of_str)
    except ValueError:
        return ToolError(
            code="INVALID_AS_OF",
            message=(
                f"Cannot parse as_of: {as_of_str!r}. "
                "Use ISO 8601 with timezone, e.g. 2026-04-22T22:30:00+00:00"
            ),
        )
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return ToolError(
            code="NAIVE_AS_OF",
            message=f"as_of must include a timezone offset. Got naive datetime: {as_of_str!r}",
        )
    return dt.astimezone(timezone.utc)


def _team_name(store: DataStore, team_id: str) -> str:
    rows = store.teams.filter(pl.col("team_id") == team_id)
    return str(rows["team_name"][0]) if not rows.is_empty() else team_id


def _player_name(store: DataStore, player_id: str) -> str:
    rows = store.players.filter(pl.col("player_id") == player_id)
    return str(rows["player_name"][0]) if not rows.is_empty() else player_id


def _fact_to_out(f) -> FactOut:
    return FactOut(
        fact_id=f.fact_id,
        fixture_id=f.fixture_id,
        fact_type=f.fact_type.value,
        text=f.text,
        values=f.values,
        display=f.display,
        qualifiers=f.qualifiers,
        salience=f.salience,
        subjects=[SubjectOut(kind=s.kind, id=s.id, name=s.name) for s in f.subjects],
    )


# ---------------------------------------------------------------------------
# Tool helpers (pure functions — called by MCP wrappers and directly in tests)
# ---------------------------------------------------------------------------


def tool_resolve_entity(
    store: DataStore,
    name: str,
    kind: Literal["team", "player"],
) -> ResolveEntityOutput:
    """Return ranked entity candidates for name.

    A healthy response has candidates[0].score == 1.0 for an exact match.
    Multiple candidates with score < 1.0 means the name is ambiguous — the
    caller must not silently pick one.
    """
    candidates = _resolve_entity_core(store, name, kind)
    return ResolveEntityOutput(
        candidates=[
            CandidateOut(
                id=c.id,
                name=c.name,
                score=c.score,
                kind=c.kind,
                team_id=c.team_id,
                team_name=c.team_name,
            )
            for c in candidates
        ]
    )


def tool_list_fixtures(
    store: DataStore,
    start_date: str,
    end_date: str,
    team_id: str | None = None,
) -> ListFixturesOutput | ToolError:
    """Return fixtures with kickoff in [start_date, end_date] (inclusive, UTC dates).

    A healthy response is a list of fixtures.  Empty means no games in that
    range (or no games for the given team).  start_date and end_date are
    YYYY-MM-DD strings.
    """
    try:
        start_dt = datetime.fromisoformat(f"{start_date}T00:00:00+00:00")
        end_dt = datetime.fromisoformat(f"{end_date}T23:59:59+00:00")
    except ValueError as e:
        return ToolError(code="INVALID_DATE", message=f"Cannot parse date: {e}")

    games = store.games.filter(
        (pl.col("date_time_utc") >= start_dt) & (pl.col("date_time_utc") <= end_dt)
    )
    if team_id:
        games = games.filter(
            (pl.col("home_team_id") == team_id) | (pl.col("away_team_id") == team_id)
        )

    team_name_map = {r["team_id"]: r["team_name"] for r in store.teams.iter_rows(named=True)}
    fixtures = []
    for row in games.sort("date_time_utc").iter_rows(named=True):
        fixtures.append(
            FixtureOut(
                fixture_id=row["game_id"],
                home_team_id=row["home_team_id"],
                home_team_name=team_name_map.get(row["home_team_id"], row["home_team_id"]),
                away_team_id=row["away_team_id"],
                away_team_name=team_name_map.get(row["away_team_id"], row["away_team_id"]),
                kickoff=row["date_time_utc"].isoformat(),
                season_name=row["season_name"],
                knockout_game=bool(row["knockout_game"]),
            )
        )
    return ListFixturesOutput(fixtures=fixtures)


def tool_get_team_form(
    store: DataStore,
    team_id: str,
    as_of: str,
    n: int = 5,
) -> TeamFormOutput | ToolError:
    """Return the last n results for team_id before as_of with W/D/L/GF/GA summary.

    A healthy response has results sorted oldest-first with n <= requested n.
    Returns ToolError if as_of is naive or malformed.
    """
    dt = _parse_as_of(as_of)
    if isinstance(dt, ToolError):
        return dt

    games_before = get_games_before(store, dt)
    home = games_before.filter(pl.col("home_team_id") == team_id).with_columns(
        pl.col("away_team_id").alias("opponent_id"),
        pl.col("home_score").alias("gf"),
        pl.col("away_score").alias("ga"),
        pl.lit(True).alias("is_home"),
    )
    away = games_before.filter(pl.col("away_team_id") == team_id).with_columns(
        pl.col("home_team_id").alias("opponent_id"),
        pl.col("away_score").alias("gf"),
        pl.col("home_score").alias("ga"),
        pl.lit(False).alias("is_home"),
    )
    cols = ["game_id", "date_time_utc", "opponent_id", "gf", "ga", "is_home"]
    all_games = pl.concat([home.select(cols), away.select(cols)]).sort("date_time_utc")
    recent = all_games.tail(n)

    team_name_map = {r["team_id"]: r["team_name"] for r in store.teams.iter_rows(named=True)}
    wins = draws = losses = goals_for = goals_against = 0
    results = []
    for row in recent.iter_rows(named=True):
        gf, ga = int(row["gf"]), int(row["ga"])
        result: Literal["W", "D", "L"] = "W" if gf > ga else ("D" if gf == ga else "L")
        wins += gf > ga
        draws += gf == ga
        losses += gf < ga
        goals_for += gf
        goals_against += ga
        opp_id = row["opponent_id"]
        results.append(
            GameResult(
                game_id=row["game_id"],
                date=row["date_time_utc"].isoformat(),
                opponent_id=opp_id,
                opponent_name=team_name_map.get(opp_id, opp_id),
                is_home=bool(row["is_home"]),
                goals_for=gf,
                goals_against=ga,
                result=result,
            )
        )

    return TeamFormOutput(
        team_id=team_id,
        team_name=_team_name(store, team_id),
        n=len(results),
        wins=wins,
        draws=draws,
        losses=losses,
        goals_for=goals_for,
        goals_against=goals_against,
        results=results,
    )


def tool_get_head_to_head(
    store: DataStore,
    team_a_id: str,
    team_b_id: str,
    as_of: str,
    n: int | None = None,
) -> HeadToHeadOutput | ToolError:
    """Return all meetings between team_a_id and team_b_id before as_of.

    n limits to the most recent n meetings.  A healthy response has total > 0
    and meetings sorted oldest-first.  Returns ToolError if as_of is naive.
    """
    dt = _parse_as_of(as_of)
    if isinstance(dt, ToolError):
        return dt

    games_before = get_games_before(store, dt)
    h2h = games_before.filter(
        ((pl.col("home_team_id") == team_a_id) & (pl.col("away_team_id") == team_b_id))
        | ((pl.col("home_team_id") == team_b_id) & (pl.col("away_team_id") == team_a_id))
    ).sort("date_time_utc")

    if n is not None:
        h2h = h2h.tail(n)

    team_a_wins = draws = team_b_wins = 0
    meetings = []
    for row in h2h.iter_rows(named=True):
        hs, as_ = int(row["home_score"]), int(row["away_score"])
        home_is_a = row["home_team_id"] == team_a_id
        a_goals = hs if home_is_a else as_
        b_goals = as_ if home_is_a else hs
        if a_goals > b_goals:
            team_a_wins += 1
        elif a_goals < b_goals:
            team_b_wins += 1
        else:
            draws += 1
        meetings.append(
            H2HMeeting(
                game_id=row["game_id"],
                date=row["date_time_utc"].isoformat(),
                home_team_id=row["home_team_id"],
                away_team_id=row["away_team_id"],
                home_score=hs,
                away_score=as_,
                knockout_game=bool(row["knockout_game"]),
            )
        )

    return HeadToHeadOutput(
        team_a_id=team_a_id,
        team_b_id=team_b_id,
        team_a_wins=team_a_wins,
        team_b_wins=team_b_wins,
        draws=draws,
        total=len(meetings),
        meetings=meetings,
    )


def tool_get_team_season_stats(
    store: DataStore,
    team_id: str,
    season_name: str,
    as_of: str,
) -> TeamSeasonStatsOutput | ToolError:
    """Return season-to-date totals and league rank for team_id in season_name before as_of.

    A healthy response has pts_rank in [1, n_teams] and n_teams >= 1.
    Returns ToolError if as_of is naive or the team has no games in the season.
    """
    dt = _parse_as_of(as_of)
    if isinstance(dt, ToolError):
        return dt

    games_before = get_games_before(store, dt)
    reg = games_before.filter(
        (pl.col("season_name") == season_name) & (pl.col("knockout_game") == False)  # noqa: E712
    )

    if reg.is_empty():
        return ToolError(
            code="NO_DATA",
            message=f"No regular-season games found for season {season_name!r} before {as_of}",
        )

    # Standings for all teams
    home = reg.select(
        pl.col("home_team_id").alias("team_id"),
        pl.col("home_score").alias("gf"),
        pl.col("away_score").alias("ga"),
        (pl.col("home_score") > pl.col("away_score")).cast(pl.Int32).alias("win"),
        (pl.col("home_score") == pl.col("away_score")).cast(pl.Int32).alias("draw"),
    )
    away = reg.select(
        pl.col("away_team_id").alias("team_id"),
        pl.col("away_score").alias("gf"),
        pl.col("home_score").alias("ga"),
        (pl.col("away_score") > pl.col("home_score")).cast(pl.Int32).alias("win"),
        (pl.col("away_score") == pl.col("home_score")).cast(pl.Int32).alias("draw"),
    )
    all_rows = pl.concat([home, away])
    standings = (
        all_rows.group_by("team_id")
        .agg(
            pl.col("win").sum().alias("wins"),
            pl.col("draw").sum().alias("draws"),
            pl.len().alias("games_played"),
            pl.col("gf").sum().alias("goals_for"),
            pl.col("ga").sum().alias("goals_against"),
        )
        .with_columns(
            (pl.col("games_played") - pl.col("wins") - pl.col("draws")).alias("losses"),
            (pl.col("wins") * 3 + pl.col("draws")).alias("points"),
        )
        .with_columns(
            pl.col("points").rank(method="min", descending=True).cast(pl.Int32).alias("pts_rank"),
        )
    )

    team_row = standings.filter(pl.col("team_id") == team_id)
    if team_row.is_empty():
        return ToolError(
            code="NO_DATA",
            message=f"No data for team {team_id!r} in season {season_name!r} before {as_of}",
        )

    # xG totals for the team
    txg = store.team_xg.filter(
        (pl.col("team_id") == team_id)
        & (pl.col("date_time_utc") < dt)
        & (pl.col("season_name") == season_name)
    )
    xgoals_for = round(
        float(txg["xgoals_for"].cast(pl.Float64, strict=False).fill_null(0.0).sum())
        if not txg.is_empty()
        else 0.0,
        1,
    )

    r = team_row.to_dicts()[0]
    return TeamSeasonStatsOutput(
        team_id=team_id,
        team_name=_team_name(store, team_id),
        season_name=season_name,
        games_played=int(r["games_played"]),
        wins=int(r["wins"]),
        draws=int(r["draws"]),
        losses=int(r["losses"]),
        points=int(r["points"]),
        goals_for=int(r["goals_for"]),
        goals_against=int(r["goals_against"]),
        xgoals_for=xgoals_for,
        pts_rank=int(r["pts_rank"]),
        n_teams=len(standings),
    )


def tool_get_player_stats(
    store: DataStore,
    player_id: str,
    as_of: str,
    window: int = 5,
) -> PlayerStatsOutput | ToolError:
    """Return goal and appearance totals for player_id before as_of.

    total_appearances counts games with minutes_played > 0.  last_n_* covers
    the most recent window appearances.  season_name is the most recent season
    in the window.  Returns ToolError if as_of is naive or no data exists.
    """
    dt = _parse_as_of(as_of)
    if isinstance(dt, ToolError):
        return dt

    pxg = get_player_xg_before(store, player_id, dt)
    if pxg.is_empty():
        return ToolError(
            code="NO_DATA",
            message=f"No player stats found for player_id {player_id!r} before {as_of}",
        )

    # Filter to actual appearances
    if "minutes_played" in pxg.columns:
        played = pxg.filter(pl.col("minutes_played") > 0).sort("date_time_utc")
    else:
        played = pxg.sort("date_time_utc")

    total_appearances = len(played)

    # Most recent season
    season_name: str | None = None
    if "season_name" in played.columns and not played.is_empty():
        season_name = str(played["season_name"][-1])

    # Season goals (most recent season)
    if season_name and "season_name" in played.columns:
        season_rows = played.filter(pl.col("season_name") == season_name)
    else:
        season_rows = played
    season_goals = int(season_rows["goals"].sum()) if not season_rows.is_empty() else 0

    # Last window appearances
    last_n = played.tail(window)
    last_n_goals = int(last_n["goals"].sum()) if not last_n.is_empty() else 0

    # Most recent team
    team_id: str | None = None
    team_name: str | None = None
    if not played.is_empty() and "team_id" in played.columns:
        team_id = str(played["team_id"][-1])
        team_name = _team_name(store, team_id)

    return PlayerStatsOutput(
        player_id=player_id,
        player_name=_player_name(store, player_id),
        team_id=team_id,
        team_name=team_name,
        season_name=season_name,
        total_appearances=total_appearances,
        season_goals=season_goals,
        last_n_appearances=len(last_n),
        last_n_goals=last_n_goals,
    )


def tool_search_storylines(
    retriever: SalienceRetriever,
    fixture_id: str,
    query: str,
    k: int = 10,
) -> SearchStorylinesOutput | ToolError:
    """Return up to k storyline facts for fixture_id, ranked by salience.

    A healthy response has facts with salience in [0, 1] and fact_type values
    matching FactType enum values.  If query names a fact type (e.g. "STREAK",
    "player scoring"), only facts of that type are returned.  An empty facts
    list means no facts were generated (early season, missing data).
    Returns ToolError if fixture_id is not found.
    """
    try:
        facts = retriever.search(fixture_id, query, k)
    except KeyError:
        return ToolError(
            code="FIXTURE_NOT_FOUND",
            message=f"fixture_id {fixture_id!r} not found in the data cache",
        )

    return SearchStorylinesOutput(
        fixture_id=fixture_id,
        query=query,
        k=k,
        facts=[_fact_to_out(f) for f in facts],
    )


def tool_get_fact(
    retriever: SalienceRetriever,
    fact_id: str,
) -> FactOut | ToolError:
    """Return a single fact by its stable fact_id.

    A healthy response is a FactOut with matching fact_id.
    Returns ToolError if the fact is not found.
    """
    fact = retriever.get_by_id(fact_id)
    if fact is None:
        return ToolError(
            code="FACT_NOT_FOUND",
            message=f"fact_id {fact_id!r} not found",
        )
    return _fact_to_out(fact)


# ---------------------------------------------------------------------------
# FastMCP tool registrations
# ---------------------------------------------------------------------------


@mcp.tool()
def resolve_entity(
    name: str,
    kind: Literal["team", "player"],
) -> ResolveEntityOutput:
    """Resolve a team or player name to ranked entity candidates.

    Returns up to 5 candidates sorted by match score descending.  An exact
    match has score 1.0.  Multiple candidates with score < 1.0 means the name
    is ambiguous — do not guess; show candidates to the user.  An empty list
    means no match was found.
    """
    return tool_resolve_entity(_store, name, kind)


@mcp.tool()
def list_fixtures(
    start_date: str,
    end_date: str,
    team_id: str | None = None,
) -> ListFixturesOutput | ToolError:
    """List fixtures with kickoff between start_date and end_date (YYYY-MM-DD, UTC).

    Optionally filter by team_id.  Returns a list of fixtures sorted by kickoff
    ascending.  A healthy response has fixtures with valid game_ids usable with
    search_storylines.
    """
    return tool_list_fixtures(_store, start_date, end_date, team_id)


@mcp.tool()
def get_team_form(
    team_id: str,
    as_of: str,
    n: int = 5,
) -> TeamFormOutput | ToolError:
    """Return the last n results for a team before as_of.

    as_of must be an ISO 8601 string with a timezone offset (e.g.
    2026-04-22T22:30:00+00:00).  Naive datetimes are rejected.
    A healthy response has n <= requested n and results sorted oldest-first.
    """
    return tool_get_team_form(_store, team_id, as_of, n)


@mcp.tool()
def get_head_to_head(
    team_a_id: str,
    team_b_id: str,
    as_of: str,
    n: int | None = None,
) -> HeadToHeadOutput | ToolError:
    """Return head-to-head record and meetings between two teams before as_of.

    as_of must be timezone-aware.  n limits to the most recent n meetings;
    omit for all meetings.  A healthy response has meetings sorted oldest-first.
    """
    return tool_get_head_to_head(_store, team_a_id, team_b_id, as_of, n)


@mcp.tool()
def get_team_season_stats(
    team_id: str,
    season_name: str,
    as_of: str,
) -> TeamSeasonStatsOutput | ToolError:
    """Return season-to-date standings stats and league rank for a team.

    as_of must be timezone-aware.  Uses regular-season games only.
    A healthy response has pts_rank in [1, n_teams].
    """
    return tool_get_team_season_stats(_store, team_id, season_name, as_of)


@mcp.tool()
def get_player_stats(
    player_id: str,
    as_of: str,
    window: int = 5,
) -> PlayerStatsOutput | ToolError:
    """Return goal and appearance totals for a player before as_of.

    as_of must be timezone-aware.  window is the last-N appearances for
    last_n_* fields.  Only games with minutes_played > 0 count as appearances.
    A healthy response has total_appearances >= last_n_appearances.
    """
    return tool_get_player_stats(_store, player_id, as_of, window)


@mcp.tool()
def search_storylines(
    fixture_id: str,
    query: str,
    k: int = 10,
) -> SearchStorylinesOutput | ToolError:
    """Return up to k storyline facts for a fixture, ranked by salience.

    If query names a fact type (e.g. 'STREAK', 'TEAM_FORM', 'player scoring'),
    only facts of that type are returned.  Otherwise all fact types are
    included.  Facts are cached per fixture for the server lifetime.
    A healthy response has facts[0].salience >= facts[-1].salience.
    """
    return tool_search_storylines(_retriever, fixture_id, query, k)


@mcp.tool()
def get_fact(fact_id: str) -> FactOut | ToolError:
    """Return a single storyline fact by its stable fact_id.

    fact_id format: {fixture_id}:{fact_type}:{subject_id}:{hash}.
    A healthy response has fact_id matching the requested id.
    Returns ToolError with code FACT_NOT_FOUND if the id is unknown.
    """
    return tool_get_fact(_retriever, fact_id)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Start the MCP server on stdio. Logs to stderr; stdout is the MCP protocol."""
    global _store, _retriever

    print("[matchday-mcp] loading DataStore...", file=sys.stderr)
    _store = DataStore.from_parquet(settings.data_dir)
    print(
        f"[matchday-mcp] loaded {len(_store.games)} games, "
        f"{len(_store.teams)} teams, {len(_store.players)} players",
        file=sys.stderr,
    )
    _retriever = SalienceRetriever(_store)
    print("[matchday-mcp] ready (stdio)", file=sys.stderr)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
