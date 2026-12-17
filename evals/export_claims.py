"""Export claims and verification results from the run log to evals/results/.

runs/ is not committed, so evals/report.py reads these exports instead. Each
line is one run: run_id, model, fixture_id, and its claims. Each claim has its
text, cited facts (id and text) and verification result, as logged.

Usage:
  uv run python evals/export_claims.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).parent.parent
RUNS_FILE = REPO / "runs" / "runs.jsonl"
RESULTS_DIR = REPO / "evals" / "results"

EXPORTS = {
    "mutation_base_v2": "claims_dev_v2.jsonl",
    "heldout_v2": "claims_heldout_v2.jsonl",
}


def select_runs(all_runs: list[dict[str, Any]], experiment: str) -> list[dict[str, Any]]:
    """Runs for one experiment. Exits unless clean, one sha, one per model and fixture."""
    runs = [r for r in all_runs if r.get("experiment") == experiment]
    keys = {(r["model"], r["fixture_id"]) for r in runs}
    shas = {r["git_sha"] for r in runs}
    if not runs or len(keys) != len(runs) or len(shas) != 1 or any(r["dirty"] for r in runs):
        sys.exit(
            f"[error] {experiment} runs must be clean, from one git sha, one per model and fixture."
        )
    return runs


def export_run(run: dict[str, Any]) -> dict[str, Any]:
    """Keep the claims, their verification and their cited fact text."""
    fact_text = {f["fact_id"]: f["text"] for f in run["retrieved_facts"]}
    claims = [
        {
            "claim_id": claim["claim_id"],
            "section": claim["section"],
            "text": claim["text"],
            # text is null when the claim cites a fact that was not retrieved
            "cited_facts": [
                {"fact_id": fid, "text": fact_text.get(fid)} for fid in claim["fact_ids"]
            ],
            "verification": {k: result[k] for k in ("status", "error_types", "reason")},
        }
        for claim, result in zip(run["claims"], run["verification"], strict=True)
        if claim["claim_id"] == result["claim_id"]
    ]
    if len(claims) != len(run["claims"]):
        sys.exit(f"[error] claims and verification do not line up in run {run['run_id']}.")
    return {
        "run_id": run["run_id"],
        "model": run["model"],
        "fixture_id": run["fixture_id"],
        "claims": claims,
    }


def main() -> None:
    if not RUNS_FILE.exists():
        sys.exit(f"[error] {RUNS_FILE} not found.")
    with RUNS_FILE.open(encoding="utf-8") as f:
        all_runs = [json.loads(line) for line in f if line.strip()]
    for experiment, name in EXPORTS.items():
        rows = [export_run(r) for r in select_runs(all_runs, experiment)]
        with (RESULTS_DIR / name).open("w", encoding="utf-8") as out:
            out.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
        print(f"Wrote {name}: {len(rows)} runs, {sum(len(r['claims']) for r in rows)} claims")


if __name__ == "__main__":
    main()
