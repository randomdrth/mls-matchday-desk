"""Pydantic input and output schemas for MCP server tools."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Shared error
# ---------------------------------------------------------------------------


class ToolError(BaseModel):
    code: str
    message: str


# ---------------------------------------------------------------------------
# resolve_entity
# ---------------------------------------------------------------------------


class CandidateOut(BaseModel):
    id: str
    name: str
    score: float
    kind: Literal["team", "player"]
    team_id: str | None = None
    team_name: str | None = None


class ResolveEntityOutput(BaseModel):
    candidates: list[CandidateOut]


# ---------------------------------------------------------------------------
# list_fixtures
# ---------------------------------------------------------------------------


class FixtureOut(BaseModel):
    fixture_id: str
    home_team_id: str
    home_team_name: str
    away_team_id: str
    away_team_name: str
    kickoff: str  # ISO 8601
    season_name: str
    knockout_game: bool


class ListFixturesOutput(BaseModel):
    fixtures: list[FixtureOut]


# ---------------------------------------------------------------------------
# get_team_form
# ---------------------------------------------------------------------------


class GameResult(BaseModel):
    game_id: str
    date: str  # ISO 8601
    opponent_id: str
    opponent_name: str
    is_home: bool
    goals_for: int
    goals_against: int
    result: Literal["W", "D", "L"]


class TeamFormOutput(BaseModel):
    team_id: str
    team_name: str
    n: int  # actual number of results returned (may be < requested)
    wins: int
    draws: int
    losses: int
    goals_for: int
    goals_against: int
    results: list[GameResult]  # most recent n, oldest first


# ---------------------------------------------------------------------------
# get_head_to_head
# ---------------------------------------------------------------------------


class H2HMeeting(BaseModel):
    game_id: str
    date: str  # ISO 8601
    home_team_id: str
    away_team_id: str
    home_score: int
    away_score: int
    knockout_game: bool


class HeadToHeadOutput(BaseModel):
    team_a_id: str
    team_b_id: str
    team_a_wins: int
    team_b_wins: int
    draws: int
    total: int
    meetings: list[H2HMeeting]  # oldest first


# ---------------------------------------------------------------------------
# get_team_season_stats
# ---------------------------------------------------------------------------


class TeamSeasonStatsOutput(BaseModel):
    team_id: str
    team_name: str
    season_name: str
    games_played: int
    wins: int
    draws: int
    losses: int
    points: int
    goals_for: int
    goals_against: int
    xgoals_for: float
    pts_rank: int  # rank among all teams with data in this season before as_of
    n_teams: int  # total teams with data for this season before as_of


# ---------------------------------------------------------------------------
# get_player_stats
# ---------------------------------------------------------------------------


class PlayerStatsOutput(BaseModel):
    player_id: str
    player_name: str
    team_id: str | None
    team_name: str | None
    season_name: str | None  # most recent season in the window
    total_appearances: int  # all games before as_of with minutes_played > 0
    season_goals: int  # goals in most recent season
    last_n_appearances: int  # actual count (may be < window)
    last_n_goals: int


# ---------------------------------------------------------------------------
# search_storylines
# ---------------------------------------------------------------------------


class SubjectOut(BaseModel):
    kind: str
    id: str
    name: str


class FactOut(BaseModel):
    fact_id: str
    fixture_id: str
    fact_type: str
    text: str
    values: dict[str, int | float | str]
    display: dict[str, str]
    qualifiers: list[str]
    salience: float
    subjects: list[SubjectOut]


class SearchStorylinesOutput(BaseModel):
    fixture_id: str
    query: str
    k: int
    facts: list[FactOut]


# ---------------------------------------------------------------------------
# get_fact
# ---------------------------------------------------------------------------

# Output reuses FactOut above.
