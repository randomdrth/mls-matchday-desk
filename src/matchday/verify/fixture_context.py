"""Fixture context record (F0).

Provides kickoff date, time (ET), home team, and away team as a citable
fact for the verifier.  Not a storyline fact type; the 8-type count is
unchanged.  Injected as label "F0" by the retrieve node.
"""

from __future__ import annotations

import hashlib
import zoneinfo

from matchday.data.models import Fixture
from matchday.facts.models import EntityRef, Fact, FactType, SourceRef

_NY = zoneinfo.ZoneInfo("America/New_York")


def make_fixture_context_fact(fixture: Fixture, team_names: dict[str, str]) -> Fact:
    """Build the F0 fixture-context record.

    Returns a Fact whose values/display contain:
    - kickoff date string ("April 22, 2026")
    - kickoff time ET ("10:30 PM")
    - kickoff components (day, month, year, hour, minute)
    - home/away team names and IDs

    Healthy response: fact_type == FIXTURE_CONTEXT, two team subjects.
    """
    home_id = fixture.home_team_id
    away_id = fixture.away_team_id
    home_name = team_names.get(home_id, home_id)
    away_name = team_names.get(away_id, away_id)

    kickoff_ny = fixture.kickoff.astimezone(_NY)
    # e.g. "April 22, 2026"
    date_str = kickoff_ny.strftime("%B %-d, %Y")
    # e.g. "10:30 PM"
    time_str = kickoff_ny.strftime("%-I:%M %p")
    kickoff_display = f"{date_str} at {time_str} ET"

    raw = f"{fixture.game_id}:FIXTURE_CONTEXT"
    short_hash = hashlib.md5(raw.encode()).hexdigest()[:8]
    fact_id = f"{fixture.game_id}:FIXTURE_CONTEXT:fixture:{short_hash}"

    return Fact(
        fact_id=fact_id,
        fixture_id=fixture.game_id,
        fact_type=FactType.FIXTURE_CONTEXT,
        as_of=fixture.kickoff,
        subjects=[
            EntityRef(kind="team", id=home_id, name=home_name),
            EntityRef(kind="team", id=away_id, name=away_name),
        ],
        text=f"{home_name} host {away_name} on {date_str} at {time_str} ET.",
        values={
            "home_team_id": home_id,
            "away_team_id": away_id,
            "kickoff_date": date_str,
            "kickoff_time_et": time_str,
            "kickoff_day": kickoff_ny.day,
            "kickoff_month": kickoff_ny.month,
            "kickoff_year": kickoff_ny.year,
            "kickoff_hour": kickoff_ny.hour,
            "kickoff_minute": kickoff_ny.minute,
        },
        display={
            "kickoff": kickoff_display,
            "date": date_str,
            "time_et": f"{time_str} ET",
        },
        qualifiers=["kickoff", "fixture context"],
        salience=1.0,
        source=SourceRef(table="fixture", filters={}, game_ids=[fixture.game_id]),
    )
