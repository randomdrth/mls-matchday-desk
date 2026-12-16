from __future__ import annotations

import unicodedata
from typing import Literal

from rapidfuzz import fuzz

from matchday.data.models import Candidate
from matchday.data.store import DataStore

# Common nicknames that would score poorly in fuzzy matching.
# Values must exactly match a team_name in the cache.
TEAM_ALIASES: dict[str, str] = {
    "galaxy": "LA Galaxy",
    "lafc": "Los Angeles FC",
    # "united" removed: D.C. United and Minnesota United FC also contain "united"
    "atl united": "Atlanta United FC",
    "five stripes": "Atlanta United FC",
    "nycfc": "New York City FC",
    "red bulls": "New York Red Bulls",
    "rbny": "New York Red Bulls",
    "sounders": "Seattle Sounders FC",
    "timbers": "Portland Timbers FC",
    "skc": "Sporting Kansas City",
    "sporting": "Sporting Kansas City",
    "rapids": "Colorado Rapids",
    "fire": "Chicago Fire FC",
    "crew": "Columbus Crew",
    "dc united": "D.C. United",
    "dcu": "D.C. United",
    "tfc": "Toronto FC",
    "montreal": "CF Montréal",
    "cf montreal": "CF Montréal",
    "whitecaps": "Vancouver Whitecaps FC",
    "caps": "Vancouver Whitecaps FC",
    "union": "Philadelphia Union",
    "revolution": "New England Revolution",
    "revs": "New England Revolution",
    "rsl": "Real Salt Lake",
    "dynamo": "Houston Dynamo FC",
    "loons": "Minnesota United FC",
    "earthquakes": "San Jose Earthquakes",
    "quakes": "San Jose Earthquakes",
    "lions": "Orlando City SC",
    "inter miami": "Inter Miami CF",
    "herons": "Inter Miami CF",
}

# Fuzzy match threshold: scores below this are dropped (0-100 scale before /100)
_FUZZY_THRESHOLD = 50


def _normalize(s: str) -> str:
    """Accent-strip and lowercase for consistent matching."""
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower().strip()


def _get_most_recent_teams(store: DataStore) -> dict[str, tuple[str, str]]:
    """Return {player_id: (team_id, team_name)} for each player's most recent game."""
    px = store.player_xg
    if px.is_empty() or "player_id" not in px.columns:
        return {}
    if "date_time_utc" in px.columns:
        px = px.sort("date_time_utc", descending=True)
    latest = px.unique(subset=["player_id"], keep="first").select(["player_id", "team_id"])
    team_name_map = {r["team_id"]: r["team_name"] for r in store.teams.iter_rows(named=True)}
    return {
        r["player_id"]: (r["team_id"], team_name_map.get(r["team_id"], r["team_id"]))
        for r in latest.iter_rows(named=True)
    }


def _resolve_team(store: DataStore, name: str, top_n: int) -> list[Candidate]:
    norm = _normalize(name)
    alias_map = {_normalize(k): _normalize(v) for k, v in TEAM_ALIASES.items()}
    # If input matches an alias, treat it as the canonical normalized name for matching
    alias_norm = alias_map.get(norm)

    hits: dict[str, tuple[float, str]] = {}  # team_id -> (score, canonical_name)

    for row in store.teams.iter_rows(named=True):
        tid = row["team_id"]
        canonical = row["team_name"]
        field_norms = {
            _normalize(row[f])
            for f in ("team_name", "team_short_name", "team_abbreviation")
            if row.get(f)
        }

        # 1. Exact match on any name field
        if norm in field_norms:
            hits[tid] = (1.0, canonical)
            continue

        # 2. Alias match: alias resolves to this canonical name
        if alias_norm and _normalize(canonical) == alias_norm:
            hits[tid] = (1.0, canonical)
            continue

        # 3. Rapidfuzz against canonical name
        score = fuzz.WRatio(norm, _normalize(canonical))
        if score >= _FUZZY_THRESHOLD:
            hits[tid] = (round(score / 100 * 0.9, 4), canonical)

    ranked = sorted(hits.items(), key=lambda x: -x[1][0])[:top_n]
    return [
        Candidate(id=tid, name=canonical, score=score, kind="team")
        for tid, (score, canonical) in ranked
    ]


def _resolve_player(store: DataStore, name: str, top_n: int) -> list[Candidate]:
    norm = _normalize(name)
    recent_teams = _get_most_recent_teams(store)

    hits: dict[str, tuple[float, str, str | None, str | None]] = {}

    for row in store.players.iter_rows(named=True):
        pid = row["player_id"]
        canonical = row["player_name"]
        team_id, team_name = recent_teams.get(pid, (None, None))

        # 1. Exact match
        if _normalize(canonical) == norm:
            hits[pid] = (1.0, canonical, team_id, team_name)
            continue

        # 2. Rapidfuzz
        score = fuzz.WRatio(norm, _normalize(canonical))
        if score >= _FUZZY_THRESHOLD:
            hits[pid] = (round(score / 100 * 0.9, 4), canonical, team_id, team_name)

    ranked = sorted(hits.items(), key=lambda x: -x[1][0])[:top_n]
    return [
        Candidate(id=pid, name=canonical, score=score, kind="player", team_id=tid, team_name=tname)
        for pid, (score, canonical, tid, tname) in ranked
    ]


def resolve_entity(
    store: DataStore,
    name: str,
    kind: Literal["team", "player"],
    top_n: int = 5,
) -> list[Candidate]:
    """Return ranked entity candidates for name.

    Returns a list of up to top_n Candidates sorted by score descending.
    An ambiguous query returns multiple candidates; callers must not silently
    pick one when score < 1.0 and len > 1.
    Returns an empty list if no match clears the fuzzy threshold.
    """
    if kind == "team":
        return _resolve_team(store, name, top_n)
    return _resolve_player(store, name, top_n)
