"""Write the E4 review CSVs, with an empty human_label column, from claims_e4.jsonl.

Usage:
  uv run python evals/make_review_e4.py

Outputs in evals/results/ (labels are defined in evals/EXPERIMENT.md):
  review_e4_fixed.csv    every claim the loop took from FAILED/UNSUPPORTED to VERIFIED
  review_e4_flagged.csv  every claim still FAILED/UNSUPPORTED in the final notes
  review_e4_sample.csv   10 random VERIFIED claims per condition, both repeats pooled (seed 44)
Exits without writing if any of them exists, so labels are never overwritten.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from random import Random
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from evals import e4

REPO = Path(__file__).parent.parent
RESULTS_DIR = REPO / "evals" / "results"
SAMPLE_N = 10
SAMPLE_SEED = 44
COLUMNS = (
    "label_group condition repeat run_id fixture claim_id section "
    "original_text original_cited_facts revised_text revised_cited_facts "
    "status_before reason_before status_after reason_after human_label"
).split()


def _facts(content: dict[str, Any]) -> str:
    return " | ".join(
        f["text"] or f"{f['fact_id']} (not retrieved)" for f in content["cited_facts"]
    )


def run_rows(run: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per claim in the final notes. The revised columns are empty if unchanged."""
    outcomes = {o["claim_id"]: o for o in e4.claim_outcomes(run)}
    rows = []
    for claim in run["claims"]:
        result = claim["verification"]
        outcome = outcomes.get(claim["claim_id"])
        original = outcome["before"] if outcome else claim
        changed = (original["text"], _facts(original)) != (claim["text"], _facts(claim))
        rows.append(
            {
                "condition": e4.CONDITIONS[run["experiment"]].name,
                "repeat": run["seed"],
                "run_id": run["run_id"],
                "fixture": run["fixture"],
                "claim_id": claim["claim_id"],
                "section": claim["section"],
                "original_text": original["text"],
                "original_cited_facts": _facts(original),
                "revised_text": claim["text"] if changed else "",
                "revised_cited_facts": _facts(claim) if changed else "",
                "status_before": outcome["status_before"] if outcome else result["status"],
                "reason_before": outcome["reason_before"] if outcome else result["reason"],
                "status_after": result["status"],
                "reason_after": result["reason"],
                "human_label": "",
            }
        )
    return rows


def group_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Number rows by final claim and cited facts, and put equal ones together."""
    groups: dict[tuple, int] = {}
    for row in rows:
        key = (
            row["fixture"],
            row["revised_text"] or row["original_text"],
            row["revised_cited_facts"] if row["revised_text"] else row["original_cited_facts"],
        )
        row["label_group"] = groups.setdefault(key, len(groups) + 1)
    return sorted(rows, key=lambda r: r["label_group"])


def build_reviews(runs: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Rows for each output file."""
    rows = [row for run in runs for row in run_rows(run)]
    verified = [r for r in rows if r["status_after"] == "VERIFIED"]
    rng = Random(SAMPLE_SEED)
    sample = []
    for name in dict.fromkeys(c.name for c in e4.CONDITIONS.values()):
        pool = [r for r in verified if r["condition"] == name]
        sample += rng.sample(pool, min(SAMPLE_N, len(pool)))
    files = {
        "review_e4_fixed.csv": [r for r in verified if r["status_before"] != "VERIFIED"],
        "review_e4_flagged.csv": [r for r in rows if r["status_after"] != "VERIFIED"],
        "review_e4_sample.csv": sample,
    }
    return {name: group_rows([dict(r) for r in picked]) for name, picked in files.items()}


def write_reviews(results_dir: Path = RESULTS_DIR) -> None:
    export = results_dir / e4.EXPORT_NAME
    if not export.exists():
        sys.exit(f"[error] {export} not found. Run evals/export_claims.py --experiment e4 first.")
    with export.open(encoding="utf-8") as f:
        files = build_reviews([json.loads(line) for line in f])
    existing = [name for name in files if (results_dir / name).exists()]
    if existing:
        sys.exit(f"[error] not overwriting {', '.join(existing)}")
    for name, rows in files.items():
        with (results_dir / name).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        groups = len({r["label_group"] for r in rows})
        print(f"Wrote {name}: {len(rows)} rows, {groups} distinct claims")


if __name__ == "__main__":
    write_reviews()
