"""STREAK generator: current winning/unbeaten/winless/scoring/clean-sheet streaks >= 3.

Deduplication rule: when nested streaks have the same length, only the strongest is emitted.
- winning(N) implies unbeaten(N) and scoring(N) -> drop the weaker two
- clean_sheet(N) implies unbeaten(N) -> drop unbeaten when lengths match

Season scope: when every game in the streak is a regular-season game of the fixture's
season, the text says so ("..., all in the 2026 regular season."), `season_scoped` is "yes",
display carries `season_year`, and the season qualifiers are added. Otherwise the streak
may cross seasons or include playoff games, and the text states no scope.
"""

from __future__ import annotations

from typing import Callable

import polars as pl

from matchday.data.asof import get_games_before
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

from ._common import fact_id, team_name, team_perspective

_STREAK_DEFS: list[tuple[str, Callable[[dict], bool]]] = [
    ("winning", lambda r: r["goals_for"] > r["goals_against"]),
    ("unbeaten", lambda r: r["goals_for"] >= r["goals_against"]),
    ("winless", lambda r: r["goals_for"] <= r["goals_against"]),
    ("scoring", lambda r: r["goals_for"] > 0),
    ("clean_sheet", lambda r: r["goals_against"] == 0),
]


def _streak_rows(games_desc: pl.DataFrame, check: Callable[[dict], bool]) -> list[dict]:
    """Return the rows of the current streak, most recent game first."""
    rows: list[dict] = []
    for row in games_desc.iter_rows(named=True):
        if not check(row):
            break
        rows.append(row)
    return rows


def _season_scoped(rows: list[dict], season_name: str) -> bool:
    """True when every streak game is a regular-season game of `season_name`."""
    return all(str(r["season_name"]) == str(season_name) and not r["knockout_game"] for r in rows)


def _streak_text(tname: str, subtype: str, length: int) -> str:
    if subtype == "winning":
        return f"{tname} is on a {length}-game winning streak."
    if subtype == "unbeaten":
        return f"{tname} is on a {length}-game unbeaten run."
    if subtype == "winless":
        return f"{tname} has gone {length} matches without a win."
    if subtype == "scoring":
        return f"{tname} has scored in {length} consecutive matches."
    # clean_sheet
    return f"{tname} has kept {length} consecutive clean sheets."


def _scope_suffix(text: str, season_name: str) -> str:
    """Append the season scope to a streak sentence."""
    return f"{text.removesuffix('.')}, all in the {season_name} regular season."


def generate(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Return STREAK facts for home and away teams.

    One fact per active streak type (length >= 3) per team.
    Nested same-length streaks are deduplicated: only the strongest is kept.
    """
    games_before = get_games_before(store, fixture.kickoff)
    facts: list[Fact] = []

    for team_id in [fixture.home_team_id, fixture.away_team_id]:
        tname = team_name(store, team_id)
        tgames = team_perspective(games_before, team_id)
        if tgames.is_empty():
            continue
        tgames_desc = tgames.sort("date_time_utc", descending=True)

        # Compute all streak lengths first
        lengths: dict[str, tuple[int, list[dict]]] = {}
        for subtype, check in _STREAK_DEFS:
            rows = _streak_rows(tgames_desc, check)
            if len(rows) >= 3:
                lengths[subtype] = (len(rows), rows)

        # Deduplication: winning implies unbeaten and scoring at the same length
        # clean_sheet implies unbeaten at the same length
        to_drop: set[str] = set()
        win_n = lengths.get("winning", (0,))[0]
        cs_n = lengths.get("clean_sheet", (0,))[0]
        if win_n:
            if lengths.get("unbeaten", (0,))[0] == win_n:
                to_drop.add("unbeaten")
            if lengths.get("scoring", (0,))[0] == win_n:
                to_drop.add("scoring")
        if cs_n and lengths.get("unbeaten", (0,))[0] == cs_n:
            to_drop.add("unbeaten")

        qualifier_map = {
            "winning": "winning streak",
            "unbeaten": "unbeaten run",
            "winless": "winless run",
            "scoring": "scoring run",
            "clean_sheet": "clean-sheet run",
        }

        for subtype, (length, rows) in lengths.items():
            if subtype in to_drop:
                continue

            game_ids = [r["game_id"] for r in rows]
            scoped = _season_scoped(rows, fixture.season_name)
            text = _streak_text(tname, subtype, length)
            qualifiers = [qualifier_map[subtype]]
            salience = min(length / 10.0, 1.0)
            # fact_id hashes the identity keys only, so ids do not change with scope.
            id_values: dict = {"length": length, "subtype": subtype}
            values: dict = {**id_values, "season_scoped": "yes" if scoped else "no"}
            display: dict[str, str] = {"length": str(length)}
            if scoped:
                text = _scope_suffix(text, fixture.season_name)
                display["season_year"] = str(fixture.season_name)
                qualifiers += [f"{fixture.season_name} season", "regular season"]

            facts.append(
                Fact(
                    fact_id=fact_id(
                        fixture.game_id,
                        FactType.STREAK,
                        f"{team_id}:{subtype}",
                        id_values,
                    ),
                    fixture_id=fixture.game_id,
                    fact_type=FactType.STREAK,
                    as_of=fixture.kickoff,
                    subjects=[EntityRef(kind="team", id=team_id, name=tname)],
                    text=text,
                    values=values,
                    display=display,
                    qualifiers=qualifiers,
                    salience=round(salience, 4),
                    source=SourceRef(
                        table="games",
                        filters={"team_id": team_id, "streak_type": subtype},
                        game_ids=game_ids,
                    ),
                )
            )

    return facts
