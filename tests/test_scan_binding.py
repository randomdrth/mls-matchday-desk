"""Binding scan: one passing and one failing claim per check, plus the recorded result."""

from __future__ import annotations

import pytest
from evals.scan_binding import CHECKS, load_claims, scan_claim

PLAYER = (
    "PLAYER_SCORING",
    "Hugo Cuypers has scored 13 goals for Chicago Fire FC this season (5 in his last 5 appearances).",  # noqa: E501
)
FORM = (
    "TEAM_FORM",
    "Austin FC has gone 1 win, 3 draws, 1 loss with 7 goals scored and 9 conceded in their last 5 matches.",  # noqa: E501
)
RANKS = [
    (
        "SEASON_RANK",
        "Philadelphia Union is 29th in MLS with 6 points (10 goals scored, 19 conceded) through 12 regular-season matches.",  # noqa: E501
    ),
    (
        "SEASON_RANK",
        "Orlando City SC is tied for 26th in MLS with 10 points (16 goals scored, 34 conceded) through 12 regular-season matches.",  # noqa: E501
    ),
]


def _hits(text: str, facts: list[tuple[str, str]]) -> set[str]:
    cited = [{"fact_id": f"fx:{kind}:subject:hash", "text": t} for kind, t in facts]
    return {name for name, hit in scan_claim({"text": text, "cited_facts": cited}).items() if hit}


@pytest.mark.parametrize(
    ("check", "facts", "good", "bad"),
    [
        (
            "player goals, wrong team",
            [PLAYER],
            "Cuypers has scored 13 goals for Chicago Fire FC.",
            "Cuypers has scored 13 goals for D.C. United.",
        ),
        (
            "player stat, no player named",
            [PLAYER],
            "Hugo Cuypers has 13 goals this season.",
            "Chicago Fire FC has scored 13 goals this season.",
        ),
        (
            "player last-N number",
            [PLAYER],
            "Cuypers has five goals in his last five appearances.",
            "Cuypers has scored 13 goals in his last 5 appearances.",
        ),
        (
            "wins/draws/losses",
            [FORM],
            "Austin FC has gone 1 win, 3 draws, and 1 loss.",
            "Austin FC has gone 3 wins, 1 draw, and 1 loss.",
        ),
        ("wins/draws/losses", [FORM], "Austin FC is 1-3-1.", "Austin FC is 3-1-1."),
        (
            "goals scored/conceded",
            [FORM],
            "Austin FC has scored 7 goals and conceded 9.",
            "Austin FC has scored 9 goals and conceded 7.",
        ),
        (
            "points",
            RANKS,
            "Philadelphia Union has 6 points, while Orlando City SC has 10 points.",
            "Philadelphia Union has 10 points, while Orlando City SC has 6 points.",
        ),
    ],
)
def test_check_passes_and_fails(
    check: str, facts: list[tuple[str, str]], good: str, bad: str
) -> None:
    assert check in CHECKS
    assert _hits(good, facts) == set()
    assert check in _hits(bad, facts)


def test_recorded_scan_result() -> None:
    claims = load_claims()
    hits = [
        (run_id[:8], claim["claim_id"], name)
        for _, run_id, claim in claims
        for name, problems in scan_claim(claim).items()
        if problems
    ]
    assert len(claims) == 711
    assert hits == [("37544620", "C12", "player goals, wrong team")]
