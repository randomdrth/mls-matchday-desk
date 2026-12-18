"""Load committed result files into view models for the site.

Reads only files under evals/results/ and the club color table. Never touches data/ or runs/.
"""

from __future__ import annotations

import re
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from matchday.site.diff import word_diff

CLUB_COLORS_PATH = Path(__file__).parent / "club_colors.toml"

FIXTURE_RE = re.compile(
    r"^(?P<home>.+) vs (?P<away>.+), (?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4}) "
    r"(?P<h>\d{1,2}):(?P<mi>\d{2}) (?P<ap>AM|PM) ET$"
)

STATUS = {
    "VERIFIED": ("verified", "Verified"),
    "FAILED": ("flagged", "Flagged"),
    "UNSUPPORTED": ("unsupported", "Unsupported"),
}
SECTION_LABELS = {
    "headline": "Headline",
    "form": "Form",
    "head_to_head": "Head to head",
    "players": "Players",
    "context": "Context",
}
CONDITION_LABELS = {
    "small_loopoff": "4B, loop off",
    "small_loopon": "4B, loop on",
    "large_loopoff": "9B, loop off",
    "large_loopon": "9B, loop on",
}
CONDITION_ORDER = list(CONDITION_LABELS)


# --- records as exported by evals/export_claims.py ---------------------------------------


class CitedFact(BaseModel):
    fact_id: str
    text: str


class Verification(BaseModel):
    status: str
    error_types: list[str]
    reason: str


class Claim(BaseModel):
    claim_id: str
    section: str
    text: str
    cited_facts: list[CitedFact]
    verification: Verification


class ClaimSnapshot(BaseModel):
    text: str
    cited_facts: list[CitedFact]


class Revision(BaseModel):
    round: int
    claim_id: str
    action: str
    before: ClaimSnapshot | None
    after: ClaimSnapshot | None
    status_before: str | None
    reason_before: str
    status_after: str | None
    duplicate_of: str | None


class TokenCount(BaseModel):
    node: str
    input_tokens: int
    output_tokens: int


class RunRecord(BaseModel):
    run_id: str
    model: str
    model_tag: str
    fixture_id: str
    fixture: str
    experiment: str
    seed: int
    loop: bool
    git_sha: str
    node_timings: dict[str, float]
    token_counts: list[TokenCount]
    claims: list[Claim]
    revisions: list[Revision]

    @property
    def condition(self) -> str:
        return self.experiment.removeprefix("e4_").rsplit("_s", 1)[0]


def load_runs(path: Path) -> list[RunRecord]:
    with path.open(encoding="utf-8") as f:
        return [RunRecord.model_validate_json(line) for line in f if line.strip()]


# --- fixtures and teams -----------------------------------------------------------------


class Fixture(BaseModel):
    home: str
    away: str
    kickoff: datetime


def parse_fixture(s: str) -> Fixture:
    """Parse 'Home vs Away, M/D/YYYY H:MM PM ET'. Times in run records are New York time."""
    m = FIXTURE_RE.match(s)
    if not m:
        raise ValueError(f"cannot parse fixture string: {s!r}")
    hour = int(m["h"]) % 12 + (12 if m["ap"] == "PM" else 0)
    kickoff = datetime(int(m["y"]), int(m["m"]), int(m["d"]), hour, int(m["mi"]))
    return Fixture(home=m["home"], away=m["away"], kickoff=kickoff)


def match_sheet_time(dt: datetime) -> str:
    """'Wed 22 Apr · 7:30 PM ET'."""
    hour = dt.hour % 12 or 12
    ampm = "PM" if dt.hour >= 12 else "AM"
    return f"{dt:%a} {dt.day} {dt:%b} · {hour}:{dt:%M} {ampm} ET"


def load_club_colors(path: Path = CLUB_COLORS_PATH) -> dict[str, str]:
    with path.open("rb") as f:
        clubs = tomllib.load(f)["clubs"]
    bad = [k for k, v in clubs.items() if not re.fullmatch(r"#[0-9A-Fa-f]{6}", v)]
    if bad:
        raise ValueError(f"club_colors.toml: invalid color for {bad}")
    return clubs


def team_color(colors: dict[str, str], team: str) -> str:
    if team not in colors:
        raise KeyError(f"team {team!r} is missing from club_colors.toml")
    return colors[team]


# --- view models -----------------------------------------------------------------------


def _claim_view(dom_id: str, claim: Claim, revisions: list[Revision]) -> dict[str, Any]:
    key, label = STATUS[claim.verification.status]
    return {
        "dom_id": dom_id,
        "claim_id": claim.claim_id,
        "section": claim.section,
        "section_label": SECTION_LABELS.get(claim.section, claim.section),
        "text": claim.text,
        "status": key,
        "status_label": label,
        "reason": claim.verification.reason,
        "error_types": claim.verification.error_types,
        "cited_facts": [f.model_dump() for f in claim.cited_facts],
        "revisions": [_revision_view(v) for v in revisions],
    }


def _revision_view(v: Revision) -> dict[str, Any]:
    out: dict[str, Any] = {
        "round": v.round,
        "action": v.action,
        "status_before": v.status_before,
        "reason_before": v.reason_before,
        "diff": None,
    }
    if v.action == "fix" and v.before and v.after:
        out["diff"] = word_diff(v.before.text, v.after.text)
        out["changed"] = v.before.text != v.after.text
    return out


def _dropped_view(dom_id: str, v: Revision, section: str) -> dict[str, Any]:
    assert v.before is not None
    return {
        "dom_id": dom_id,
        "claim_id": v.claim_id,
        "section": section,
        "section_label": "Section not recorded",
        "text": v.before.text,
        "status": "dropped",
        "status_label": "Dropped by loop",
        "reason": v.reason_before,
        "error_types": [],
        "cited_facts": [f.model_dump() for f in v.before.cited_facts],
        "revisions": [_revision_view(v)],
    }


def run_view(r: RunRecord, index: int) -> dict[str, Any]:
    by_claim: dict[str, list[Revision]] = {}
    for v in r.revisions:
        by_claim.setdefault(v.claim_id, []).append(v)
    claims = [
        _claim_view(f"r{index}c{i}", c, by_claim.get(c.claim_id, []))
        for i, c in enumerate(r.claims)
    ]
    final_ids = {c.claim_id for c in r.claims}
    dropped = [
        _dropped_view(f"r{index}d{i}", v, "dropped")
        for i, v in enumerate(r.revisions)
        if v.action == "drop" and v.before is not None and v.claim_id not in final_ids
    ]
    return {
        "dom_id": f"r{index}",
        "run_id": r.run_id,
        "short_id": r.run_id[:8],
        "condition": r.condition,
        "condition_label": CONDITION_LABELS[r.condition],
        "model_tag": r.model_tag,
        "loop": r.loop,
        "seed": r.seed,
        "git_sha": r.git_sha,
        "latency": sum(r.node_timings.values()),
        "tokens": sum(t.input_tokens + t.output_tokens for t in r.token_counts),
        "claims": claims,
        "dropped": dropped,
    }


def explorer_matches(runs: list[RunRecord], colors: dict[str, str]) -> list[dict[str, Any]]:
    """Matches in kickoff order, each with its runs in condition and seed order."""
    by_fixture: dict[str, list[RunRecord]] = {}
    for r in runs:
        by_fixture.setdefault(r.fixture_id, []).append(r)
    matches = []
    for fid, rs in by_fixture.items():
        fx = parse_fixture(rs[0].fixture)
        if any(parse_fixture(x.fixture) != fx for x in rs):
            raise ValueError(f"fixture {fid}: run records disagree on the fixture string")
        rs.sort(key=lambda x: (CONDITION_ORDER.index(x.condition), x.seed))
        matches.append(
            {
                "fixture_id": fid,
                "home": fx.home,
                "away": fx.away,
                "home_color": team_color(colors, fx.home),
                "away_color": team_color(colors, fx.away),
                "kickoff": fx.kickoff,
                "kickoff_label": match_sheet_time(fx.kickoff),
                "runs": rs,
            }
        )
    matches.sort(key=lambda m: m["kickoff"])
    i = 0
    for m in matches:
        views = []
        for r in m["runs"]:
            views.append(run_view(r, i))
            i += 1
        m["runs"] = views
    return matches


def filter_index(matches: list[dict[str, Any]]) -> dict[str, Any]:
    """Small JSON index the explorer script reads to build filters and toggle cards."""
    runs = []
    claims = []
    for m in matches:
        for r in m["runs"]:
            runs.append(
                {
                    "id": r["dom_id"],
                    "match": m["fixture_id"],
                    "teams": [m["home"], m["away"]],
                    "condition": r["condition"],
                }
            )
            for c in r["claims"] + r["dropped"]:
                revised = any(v["action"] == "fix" and v.get("changed") for v in c["revisions"])
                claims.append(
                    {
                        "id": c["dom_id"],
                        "run": r["dom_id"],
                        "s": c["status"],
                        "sec": c["section"],
                        "rev": revised,
                    }
                )
    teams = sorted({t for m in matches for t in (m["home"], m["away"])})
    return {
        "matches": [
            {"id": m["fixture_id"], "label": f"{m['home']} vs {m['away']}"} for m in matches
        ],
        "teams": teams,
        "conditions": [{"id": k, "label": v} for k, v in CONDITION_LABELS.items()],
        "runs": runs,
        "claims": claims,
    }
