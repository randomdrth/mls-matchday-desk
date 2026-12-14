from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class Fixture(BaseModel):
    game_id: str
    home_team_id: str
    away_team_id: str
    kickoff: datetime  # timezone-aware UTC
    season_name: str
    knockout_game: bool


class Candidate(BaseModel):
    id: str
    name: str
    score: float  # 0.0 to 1.0
    kind: Literal["team", "player"]
    team_id: str | None = None  # players: most recent team (for disambiguation)
    team_name: str | None = None  # players: most recent team display name
