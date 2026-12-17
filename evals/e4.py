"""Shared definitions for the main experiment (E4). The design is in evals/EXPERIMENT.md."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

REPO = Path(__file__).parent.parent
FIXTURES_FILE = REPO / "evals" / "fixtures_experiment.json"
EXPORT_NAME = "claims_e4.jsonl"


class Condition(NamedTuple):
    model: str
    loop: bool
    seed: int

    @property
    def name(self) -> str:
        """The condition without its repeat, e.g. "small_loopoff"."""
        return f"{self.model}_{'loopon' if self.loop else 'loopoff'}"


# In the order they are run. The second repeat reverses the first.
_FIRST = [("small", False), ("small", True), ("large", False), ("large", True)]
_ORDER = [Condition(m, on, 42) for m, on in _FIRST] + [
    Condition(m, on, 43) for m, on in reversed(_FIRST)
]
CONDITIONS = {f"e4_{c.name}_s{c.seed}": c for c in _ORDER}


def load_fixture_ids() -> list[str]:
    return [fx["game_id"] for fx in json.loads(FIXTURES_FILE.read_text())["experiment"]]


def select(all_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The E4 runs in a run log."""
    return [r for r in all_runs if r.get("experiment") in CONDITIONS]


def find_problems(runs: list[dict[str, Any]], fixture_ids: list[str]) -> list[str]:
    """Reasons these E4 runs cannot be analyzed together. Does not check for missing runs."""
    problems = []
    if any(r["dirty"] for r in runs):
        problems.append("some runs used uncommitted code")
    for key in ("git_sha", "think", "num_ctx", "max_revise_rounds"):
        values = {r[key] for r in runs}
        if len(values) > 1:
            problems.append(f"runs differ in {key}: {sorted(values)}")
    for model in ("small", "large"):
        tags = {r["model_tag"] for r in runs if r["model"] == model}
        if len(tags) > 1:
            problems.append(f"{model} runs used different models: {sorted(tags)}")
    if any((r["model"], r["loop"], r["seed"]) != CONDITIONS[r["experiment"]] for r in runs):
        problems.append("some runs do not match their tag")
    if {r["fixture_id"] for r in runs} - set(fixture_ids):
        problems.append("some runs use a fixture outside the experiment set")
    if len({(r["experiment"], r["fixture_id"]) for r in runs}) != len(runs):
        problems.append("some fixtures ran twice under one tag")
    return problems


def claim_outcomes(run: dict[str, Any]) -> list[dict[str, Any]]:
    """What the loop did with each claim that was rejected in the draft.

    outcome is "fixed" (ends VERIFIED), "dropped" (the model removed it), "duplicate"
    (removed by code because its new text matched another claim) or "still_failing".
    before is the claim in the draft. after is its last content, or None if dropped.
    """
    history: dict[str, list[dict[str, Any]]] = {}
    for rev in run["revisions"]:
        if rev["action"] != "ignored":
            history.setdefault(rev["claim_id"], []).append(rev)
    outcomes = []
    for claim_id, revs in history.items():
        first, last = revs[0], revs[-1]
        if last["duplicate_of"]:
            outcome = "duplicate"
        elif last["action"] == "drop":
            outcome = "dropped"
        else:
            outcome = "fixed" if last["status_after"] == "VERIFIED" else "still_failing"
        outcomes.append(
            {
                "claim_id": claim_id,
                "outcome": outcome,
                "rounds": len(revs),
                "before": first["before"],
                "after": last["after"],
                "status_before": first["status_before"],
                "reason_before": first["reason_before"],
                "status_after": last["status_after"],
            }
        )
    return outcomes
