"""STREAK generator: current winning/unbeaten/winless/scoring/clean-sheet streaks >= 3."""

from __future__ import annotations

from typing import Callable

import polars as pl

from matchday.data.asof import get_games_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, team_name, team_perspective

# (streak_subtype, row_check, label, qualifier_tag, text_template)
# text_template uses {tname} and {length}
_STREAK_DEFS: list[tuple[str, Callable[[dict], bool], str]] = [
    ("winning", lambda r: r["goals_for"] > r["goals_against"], "winning"),
    ("unbeaten", lambda r: r["goals_for"] >= r["goals_against"], "unbeaten"),
    ("winless", lambda r: r["goals_for"] <= r["goals_against"], "winless"),
    ("scoring", lambda r: r["goals_for"] > 0, "scoring"),
    ("clean_sheet", lambda r: r["goals_against"] == 0, "clean-sheet"),
]


def _streak_length(
    games_desc: pl.DataFrame, check: Callable[[dict], bool]
) -> tuple[int, list[str]]:
    """Return (length, game_ids) for the current streak from most recent game."""
    length = 0
    game_ids: list[str] = []
    for row in games_desc.iter_rows(named=True):
        if check(row):
            length += 1
            game_ids.append(row["game_id"])
        else:
            break
    return length, game_ids


def _streak_text(tname: str, subtype: str, length: int) -> str:
    if subtype == "winning":
        return f"{tname} are on a {length}-game winning streak."
    if subtype == "unbeaten":
        return f"{tname} are on a {length}-game unbeaten run."
    if subtype == "winless":
        return f"{tname} have gone {length} matches without a win."
    if subtype == "scoring":
        return f"{tname} have scored in {length} consecutive matches."
    # clean_sheet
    return f"{tname} have kept {length} consecutive clean sheets."


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return STREAK facts for home and away teams.

    One fact per active streak type (length >= 3) per team.
    """
    games_before = get_games_before(store, fixture.kickoff)
    facts: list[Fact] = []

    for team_id in [fixture.home_team_id, fixture.away_team_id]:
        tname = team_name(store, team_id)
        tgames = team_perspective(games_before, team_id)
        if tgames.is_empty():
            continue
        # Most recent first for streak counting
        tgames_desc = tgames.sort("date_time_utc", descending=True)

        for subtype, check, label in _STREAK_DEFS:
            length, game_ids = _streak_length(tgames_desc, check)
            if length < 3:
                continue

            text = _streak_text(tname, subtype, length)
            # salience: min(length / 10, 1.0)
            salience = min(length / 10.0, 1.0)

            values: dict = {"length": length, "subtype": subtype}
            display: dict[str, str] = {"length": str(length)}

            qualifier_map = {
                "winning": "winning streak",
                "unbeaten": "unbeaten run",
                "winless": "winless run",
                "scoring": "scoring run",
                "clean_sheet": "clean-sheet run",
            }

            facts.append(
                Fact(
                    fact_id=fact_id(
                        fixture.game_id,
                        FactType.STREAK,
                        f"{team_id}:{subtype}",
                        values,
                    ),
                    fixture_id=fixture.game_id,
                    fact_type=FactType.STREAK,
                    as_of=fixture.kickoff,
                    subjects=[EntityRef(kind="team", id=team_id, name=tname)],
                    text=text,
                    values=values,
                    display=display,
                    qualifiers=[qualifier_map[subtype]],
                    salience=round(salience, 4),
                    source=SourceRef(
                        table="games",
                        filters={"team_id": team_id, "streak_type": subtype},
                        game_ids=game_ids,
                    ),
                )
            )

    return facts
