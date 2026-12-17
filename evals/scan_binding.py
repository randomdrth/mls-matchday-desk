"""Scan VERIFIED v2 claims for binding errors with simple text patterns.

The verifier checks that names and numbers are allowed, not that they belong
together. This scan compares each VERIFIED claim with its cited facts for six
error shapes. It reads only committed files in evals/results/.

Limits: a claim is compared only where a pattern matches its wording, and the
"checked" column says how many claims that is. Counts in verb form ("won 4 of
their last 5", "lost all 4") are not parsed; one known error of that form is in
docs/VERIFIER_BACKLOG.md. Dashed records (9-0-3) are read as
wins-draws-losses, the order the facts use. Zero hits does not mean zero errors.

Usage:
  uv run python evals/scan_binding.py
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

from matchday.data.entities import TEAM_ALIASES
from matchday.verify.extract import _SPELLED

RESULTS_DIR = Path(__file__).parent / "results"
CLAIM_FILES = ["claims_dev_v2.jsonl", "claims_heldout_v2.jsonl"]

# A check returns None when it does not apply, else a list of problems (empty = passed).
Facts = list[tuple[str, str]]  # (fact_type, fact text), both accent-stripped
Check = Callable[[str, Facts], list[str] | None]

_WORDS = {**_SPELLED, "no": 0, "none": 0}
_NUM = rf"\b(\d+|{'|'.join(_WORDS)})\b"

_PLAYER_FACT = re.compile(
    r"^(?P<player>.+?) has scored \d+ goals? for (?P<team>.+?) this season"
    r" \((?P<recent>\d+) in his last (?P<window>\d+) appearances?\)"
)
_WDL_FACT = re.compile(r"(\d+) wins?, (\d+) draws?, (\d+) loss(?:es)?")
_GOALS_FACT = re.compile(r"(\d+) goals? scored(?: and|,) (\d+) conceded")
_POINTS_FACT = re.compile(r"(\d+) points?\b")

_LAST_N = re.compile(
    rf"{_NUM}(?:\s+(?:goals?|strikes?|times?|coming|scored))*"
    rf"\s+(?:in|of)\s+(?:his|the|their)\s+last\s+{_NUM}",
    re.IGNORECASE,
)
_WDL_COUNT = re.compile(rf"{_NUM}\s+(win|draw|loss)(?:s|es)?\b", re.IGNORECASE)
_WDL_DASHED = re.compile(r"\b(\d+)-(\d+)-(\d+)\b")
_GOALS_AFTER = re.compile(rf"\b(scor|conced)(?:ed|ing)\s+(?:only\s+)?{_NUM}", re.IGNORECASE)
_GOALS_BEFORE = re.compile(rf"{_NUM}\s+(?:goals?\s+)?(scor|conced)ed\b", re.IGNORECASE)
_POINTS = re.compile(rf"{_NUM}\s+points?\b", re.IGNORECASE)


def _strip_accents(text: str) -> str:
    return unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode()


def _num(token: str) -> int:
    return int(token) if token.isdigit() else _WORDS[token.lower()]


def _build_team_forms() -> dict[str, str]:
    """Lowercase name form -> canonical team name, from the aliases and exported facts."""
    names = set(TEAM_ALIASES.values())
    for _, _, claim in load_claims():
        for fact_type, text in _facts(claim):
            if fact_type == "FIXTURE_CONTEXT":
                home, away = text.split(" on ")[0].split(" host ")
                names |= {home, away}
    forms = {_strip_accents(k).lower(): _strip_accents(v) for k, v in TEAM_ALIASES.items()}
    for name in map(_strip_accents, names):
        forms[name.lower()] = name
        forms[re.sub(r"\b(?:FC|CF|SC)\b", "", name).strip().lower()] = name
    return forms


def load_claims() -> list[tuple[str, str, dict[str, Any]]]:
    """(set name, run_id, claim) for every VERIFIED claim in the exports."""
    rows = []
    for name in CLAIM_FILES:
        with (RESULTS_DIR / name).open(encoding="utf-8") as f:
            for run in map(json.loads, f):
                rows += [
                    (name, run["run_id"], claim)
                    for claim in run["claims"]
                    if claim["verification"]["status"] == "VERIFIED"
                ]
    return rows


def _facts(claim: dict[str, Any]) -> Facts:
    # fact_id format: fixture:TYPE:subject...:hash
    return [
        (f["fact_id"].split(":")[1], _strip_accents(f["text"]))
        for f in claim["cited_facts"]
        if f["text"]
    ]


_TEAM_FORMS = _build_team_forms()
_TEAM_RE = re.compile(
    rf"\b(?:{'|'.join(map(re.escape, sorted(_TEAM_FORMS, key=len, reverse=True)))})\b",
    re.IGNORECASE,
)


def _team_mentions(text: str) -> list[tuple[int, str]]:
    """(position, canonical name). Lowercase words such as "fire" are not team names."""
    return [
        (m.start(), _TEAM_FORMS[m[0].lower()]) for m in _TEAM_RE.finditer(text) if m[0][0].isupper()
    ]


def _facts_for_team(text: str, pos: int, facts: list[str]) -> list[str]:
    """Facts about the team named last before pos. All facts if that is not clear."""
    before = [team for start, team in _team_mentions(text) if start < pos]
    matched = [f for f in facts if before and f.startswith(before[-1])]
    return matched or facts


def _player_facts(facts: Facts) -> list[re.Match[str]]:
    parsed = [_PLAYER_FACT.match(text) for kind, text in facts if kind == "PLAYER_SCORING"]
    if None in parsed:
        raise ValueError(f"unparsed PLAYER_SCORING fact: {facts}")
    return [m for m in parsed if m]


def check_player_team(text: str, facts: Facts) -> list[str] | None:
    """Player goals credited to a team other than the one in the cited fact."""
    players, mentions = _player_facts(facts), _team_mentions(text)
    if not players or not mentions:
        return None
    allowed = {team for _, fact in facts for _, team in _team_mentions(fact)}
    wrong = sorted({team for _, team in mentions} - allowed)
    return [f"claim says {team}, cited fact says {players[0]['team']}" for team in wrong]


def check_player_named(text: str, facts: Facts) -> list[str] | None:
    """Player stat stated without naming the player."""
    players = _player_facts(facts)
    if not players:
        return None
    return [
        f"{p['player']} is not named"
        for p in players
        if not any(re.search(rf"\b{re.escape(w)}\b", text) for w in p["player"].split())
    ]


def check_player_last_n(text: str, facts: Facts) -> list[str] | None:
    """Wrong "last 5" number for a player."""
    players = _player_facts(facts)
    stated = [(_num(m[1]), _num(m[2])) for m in _LAST_N.finditer(text)]
    if not players or not stated:
        return None
    allowed = {(int(p["recent"]), int(p["window"])) for p in players}
    return [f"{n} in last {w}, cited {sorted(allowed)}" for n, w in stated if (n, w) not in allowed]


def check_wdl(text: str, facts: Facts) -> list[str] | None:
    """Wins, draws or losses that do not match the cited record."""
    records = [t for kind, t in facts if kind in {"TEAM_FORM", "HOME_AWAY_RECORD"}]
    stated = [
        (m.start(), {"win": 0, "draw": 1, "loss": 2}[m[2].lower()], _num(m[1]))
        for m in _WDL_COUNT.finditer(text)
    ]
    for m in _WDL_DASHED.finditer(text):
        stated += [(m.start(), i, int(m[i + 1])) for i in range(3)]
    if not records or not stated:
        return None
    problems = []
    for pos, index, value in stated:
        allowed = {
            int(_WDL_FACT.search(t)[index + 1])  # type: ignore[index]
            for t in _facts_for_team(text, pos, records)
        }
        if value not in allowed:
            label = ("wins", "draws", "losses")[index]
            problems.append(f"{value} {label}, cited {sorted(allowed)}")
    return problems


def check_goals(text: str, facts: Facts) -> list[str] | None:
    """Goals scored and conceded swapped, or either one wrong."""
    kinds = {"TEAM_FORM", "HOME_AWAY_RECORD", "SEASON_RANK"}
    records = [t for kind, t in facts if kind in kinds]
    stated = [(m.start(), m[1].lower(), _num(m[2])) for m in _GOALS_AFTER.finditer(text)]
    stated += [(m.start(), m[2].lower(), _num(m[1])) for m in _GOALS_BEFORE.finditer(text)]
    if not records or not stated:
        return None
    problems = []
    for pos, verb, value in stated:
        group = 1 if verb == "scor" else 2
        allowed = {
            int(_GOALS_FACT.search(t)[group])  # type: ignore[index]
            for t in _facts_for_team(text, pos, records)
        }
        if value not in allowed:
            problems.append(f"{value} {verb}ed, cited {sorted(allowed)}")
    return problems


def check_points(text: str, facts: Facts) -> list[str] | None:
    """Points that do not match the cited SEASON_RANK fact."""
    ranks = [t for kind, t in facts if kind == "SEASON_RANK"]
    stated = [(m.start(), _num(m[1])) for m in _POINTS.finditer(text)]
    if not ranks or not stated:
        return None
    problems = []
    for pos, value in stated:
        allowed = {
            int(_POINTS_FACT.search(t)[1])  # type: ignore[index]
            for t in _facts_for_team(text, pos, ranks)
        }
        if value not in allowed:
            problems.append(f"{value} points, cited {sorted(allowed)}")
    return problems


CHECKS: dict[str, Check] = {
    "player goals, wrong team": check_player_team,
    "player stat, no player named": check_player_named,
    "player last-N number": check_player_last_n,
    "wins/draws/losses": check_wdl,
    "goals scored/conceded": check_goals,
    "points": check_points,
}


def scan_claim(claim: dict[str, Any]) -> dict[str, list[str] | None]:
    text, facts = _strip_accents(claim["text"]), _facts(claim)
    return {name: check(text, facts) for name, check in CHECKS.items()}


def main() -> None:
    claims = load_claims()
    checked = dict.fromkeys(CHECKS, 0)
    hits = dict.fromkeys(CHECKS, 0)
    details: list[str] = []
    hit_claims = 0
    for source, run_id, claim in claims:
        results = scan_claim(claim)
        hit_claims += any(results.values())
        for name, problems in results.items():
            checked[name] += problems is not None
            if problems:
                hits[name] += 1
                details += [
                    f"[{name}] {source} run {run_id[:8]} claim {claim['claim_id']}",
                    f"  claim:   {claim['text']}",
                    *(f"  cited:   {f['text']}" for f in claim["cited_facts"]),
                    f"  problem: {'; '.join(problems)}",
                ]
    print(f"{len(claims)} VERIFIED claims scanned, {hit_claims} with a hit\n")
    print(f"{'Check':<30} {'Checked':>8} {'Hits':>5}")
    for name in CHECKS:
        print(f"{name:<30} {checked[name]:>8} {hits[name]:>5}")
    print("\n" + "\n".join(details) if details else "\nNo hits")


if __name__ == "__main__":
    main()
