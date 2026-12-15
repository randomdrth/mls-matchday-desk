from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel


class FactType(StrEnum):
    TEAM_FORM = "TEAM_FORM"
    STREAK = "STREAK"
    HOME_AWAY_RECORD = "HOME_AWAY_RECORD"
    HEAD_TO_HEAD = "HEAD_TO_HEAD"
    SEASON_RANK = "SEASON_RANK"
    XG_DELTA = "XG_DELTA"
    PLAYER_SCORING = "PLAYER_SCORING"
    LAST_MEETING = "LAST_MEETING"
    # Not a storyline fact type; used for the fixture context record (F0)
    FIXTURE_CONTEXT = "FIXTURE_CONTEXT"


class EntityRef(BaseModel):
    kind: Literal["team", "player"]
    id: str
    name: str


class SourceRef(BaseModel):
    table: str
    filters: dict[str, str | int | float | bool]
    game_ids: list[str]


class Fact(BaseModel):
    fact_id: str  # stable: f"{fixture_id}:{fact_type}:{subject_id}:{short_hash}"
    fixture_id: str
    fact_type: FactType
    as_of: datetime  # fixture kickoff, exclusive upper bound
    subjects: list[EntityRef]
    text: str  # canonical sentence rendered by code
    values: dict[str, int | float | str]
    display: dict[str, str]  # how each value is written in text, e.g. {"xg_diff": "+4.2"}
    qualifiers: list[str]  # e.g. ["home", "last 5", "2026 season"]
    salience: float  # 0 to 1
    source: SourceRef
