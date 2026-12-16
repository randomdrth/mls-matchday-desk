"""Run log: one JSONL record per agent run in runs/."""

from __future__ import annotations

import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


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
    token_counts: list[dict[str, Any]]  # [{node, input_tokens, output_tokens}]
    parse_failures: int
    claims: list[dict[str, Any]]  # NotesDraft claims serialized
    verification: list[dict[str, Any]] = []  # ClaimResult serialized
    retrieved_facts: list[dict[str, Any]] = []  # all facts shown to the agent (SPEC 18 rule 4)
    experiment: str | None = None  # e.g. "mutation_base"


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
