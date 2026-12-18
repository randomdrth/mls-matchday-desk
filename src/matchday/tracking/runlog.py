"""Run log and review feedback: JSONL files in runs/."""

from __future__ import annotations

import json
import subprocess
import uuid
import zoneinfo
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

_NY = zoneinfo.ZoneInfo("America/New_York")


class FixtureHeader(BaseModel):
    """Minimal fixture identity stored in every run record.

    Provides enough information to render the notes header and the fixture
    label in the review page and static demo site without loading data/.
    """

    home_team_id: str
    home_team_name: str
    away_team_id: str
    away_team_name: str
    kickoff_utc: str  # ISO-8601, e.g. "2026-05-16T23:30:00+00:00"
    kickoff_et: str  # formatted for display, e.g. "5/16/2026 7:30 PM ET"
    season_name: str
    knockout_game: bool


def render_notes_header(record: "RunRecord") -> str:
    """Render the notes header line from a run record, without loading data/.

    Returns a string of the form:
        {HomeTeam} vs {AwayTeam} | {kickoff_et}

    Returns an empty string if fixture_header is not populated.
    """
    h = record.fixture_header
    if h is None:
        return ""
    return f"{h.home_team_name} vs {h.away_team_name} | {h.kickoff_et}"


def _git_sha() -> str:
    """Return the short git commit hash, or 'unknown' if unavailable."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _git_dirty() -> bool:
    """Return True if the working tree has uncommitted changes."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return bool(result.stdout.strip())
    except Exception:
        return False


def run_provenance() -> dict[str, Any]:
    """Start time and code version, taken when a run starts.

    A review can finalize the run later, from different code.
    """
    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(),
        "dirty": _git_dirty(),
    }


class RoundCounts(BaseModel):
    """Verification totals after one verify call. Round 0 is the original draft."""

    round: int
    verified: int
    failed: int
    unsupported: int


class ClaimContent(BaseModel):
    """The parts of a claim that a revision can change."""

    text: str
    fact_ids: list[str]


class RevisionAction(BaseModel):
    """What one revise round did with one claim.

    fix, drop: the model's decision.
    no_response: the model returned nothing for the claim; the original is kept.
    parse_failure: the model's output failed validation twice; the original is kept.
    ignored: the model returned an id it was not sent, or repeated one; not applied.
    """

    round: int
    claim_id: str
    action: Literal["fix", "drop", "no_response", "parse_failure", "ignored"]
    before: ClaimContent | None  # None when ignored
    after: ClaimContent | None  # None when dropped; the proposed content when ignored
    status_before: str | None
    reason_before: str = ""
    status_after: str | None  # None when dropped, ignored or removed as a duplicate
    duplicate_of: str | None = None  # id of the kept claim when removed as a duplicate


class DroppedClaim(BaseModel):
    """A claim the reviewer removed, as it was when dropped."""

    claim_id: str
    section: str
    text: str
    fact_ids: list[str]
    status: str


class ReviewRecord(BaseModel):
    """What the reviewer did with a draft. outcome is None while review is pending."""

    outcome: Literal["approved", "rejected", "skipped"] | None = None
    edited: list[str] = []  # claim ids, including any dropped later
    dropped: list[DroppedClaim] = []
    overridden: list[str] = []  # ids of claims approved without being VERIFIED
    reviewed_at: str | None = None  # None when skipped


class CitedFact(BaseModel):
    """A cited fact in a feedback row. Type and salience are None for an unknown id."""

    fact_id: str
    fact_type: str | None
    salience: float | None


class FeedbackRow(BaseModel):
    """One review action on one claim: a JSONL line in runs/feedback.jsonl.

    text_after and status_after are None when the claim does not reach the final
    notes (drop, reject). Facts that were retrieved but not cited are in the run
    record with the same run_id.
    """

    run_id: str
    fixture_id: str
    claim_id: str
    section: str
    action: Literal["approve", "reject", "edit", "drop"]
    text_before: str
    text_after: str | None
    status_before: str
    status_after: str | None
    override: bool  # approved without being VERIFIED
    cited_facts: list[CitedFact]
    timestamp: str
    reviewer: str = "unspecified"  # "smoke_test" rows must be excluded from any learning


class RunRecord(BaseModel):
    """Schema for one JSONL line in runs/."""

    run_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    fixture_id: str
    model: str  # "small" or "large"
    think: bool
    num_ctx: int
    loop: bool
    git_sha: str = Field(default_factory=_git_sha)
    dirty: bool = Field(default_factory=_git_dirty)
    node_timings: dict[str, float]  # node_name -> seconds
    token_counts: list[
        dict[str, Any]
    ]  # one per LLM call: {node, input_tokens, output_tokens}, plus round on revise
    parse_failures: int
    claims: list[dict[str, Any]]  # NotesDraft claims serialized
    verification: list[dict[str, Any]] = []  # ClaimResult serialized
    retrieved_facts: list[dict[str, Any]] = []  # all facts shown to the agent (SPEC 18 rule 4)
    fixture_header: FixtureHeader | None = None  # SPEC 18 rule 4: render header without data/
    experiment: str | None = None  # e.g. "mutation_base"
    seed: int | None = None  # None in records written before it was logged
    model_tag: str | None = None  # e.g. "qwen3.5:4b"; None in older records
    max_revise_rounds: int | None = None  # None in records written before the loop existed
    rounds_used: int = 0
    round_counts: list[RoundCounts] = []
    revisions: list[RevisionAction] = []
    # One count for the draft, then one per revise round. None in records written before
    # duplicates were removed.
    duplicates_removed: list[int] | None = None
    # Fact labels (F0, F1, ...) removed from claim text: one count for the draft, then
    # one per revise round. None in records written before labels were stripped.
    labels_stripped: list[int] | None = None
    review: ReviewRecord | None = None  # None in records written before review existed


def write_run(record: RunRecord, runs_dir: Path | str = Path("runs")) -> Path:
    """Append one JSONL record to runs/runs.jsonl.

    Creates runs_dir if it does not exist.
    Returns the path to the JSONL file.
    """
    runs_dir = Path(runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / "runs.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(record.model_dump_json() + "\n")
    return path


def find_run(run_id: str, runs_dir: Path | str = Path("runs")) -> dict[str, Any] | None:
    """Return the finalized run record with this id, or None."""
    path = Path(runs_dir) / "runs.jsonl"
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as fh:
        records = (json.loads(line) for line in fh if line.strip())
        return next((r for r in records if r["run_id"] == run_id), None)


def write_feedback(rows: list[FeedbackRow], runs_dir: Path | str = Path("runs")) -> None:
    """Append review actions to runs/feedback.jsonl."""
    with (Path(runs_dir) / "feedback.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("".join(row.model_dump_json() + "\n" for row in rows))
