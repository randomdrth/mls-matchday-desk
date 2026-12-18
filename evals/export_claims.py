"""Export claims and verification results from the run log to evals/results/.

runs/ is not committed, so evals/report.py reads these exports instead. Each
line is one run: run_id, model, fixture_id, and its claims. Each claim has its
text, cited facts (id and text) and verification result, as logged.

Usage:
  uv run python evals/export_claims.py                  # dev and held-out
  uv run python evals/export_claims.py --experiment e4  # needs all 160 E4 runs
  uv run python evals/export_claims.py --experiment demo  # runs tagged "demo", for the site
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from evals import e4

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


def export_e4_run(run: dict[str, Any]) -> dict[str, Any]:
    """export_run plus everything the E4 metrics and review CSVs need."""
    fact_text = {f["fact_id"]: f["text"] for f in run["retrieved_facts"]}

    def content(side: dict[str, Any] | None) -> dict[str, Any] | None:
        if side is None:
            return None
        cited = [{"fact_id": fid, "text": fact_text.get(fid)} for fid in side["fact_ids"]]
        return {"text": side["text"], "cited_facts": cited}

    header = run["fixture_header"]
    copied = (
        "experiment seed loop model_tag git_sha created_at parse_failures rounds_used "
        "round_counts duplicates_removed node_timings token_counts"
    ).split()
    return {
        **export_run(run),
        **{k: run[k] for k in copied},
        "fixture": f"{header['home_team_name']} vs {header['away_team_name']}, "
        f"{header['kickoff_et']}",
        "revisions": [
            {**r, "before": content(r["before"]), "after": content(r["after"])}
            for r in run["revisions"]
        ],
    }


def export_e4(all_runs: list[dict[str, Any]], results_dir: Path = RESULTS_DIR) -> None:
    """Write claims_e4.jsonl. Exits, writing nothing, unless all 160 runs are usable."""
    runs = e4.select(all_runs)
    fixture_ids = e4.load_fixture_ids()
    problems = e4.find_problems(runs, fixture_ids)
    missing = len(e4.CONDITIONS) * len(fixture_ids) - len(runs)
    if missing:
        problems.append(f"{len(runs)} E4 runs logged, {missing} missing")
    if problems:
        sys.exit("[error] " + "\n[error] ".join(problems))
    tags = list(e4.CONDITIONS)
    runs.sort(key=lambda r: (tags.index(r["experiment"]), fixture_ids.index(r["fixture_id"])))
    rows = [export_e4_run(r) for r in runs]
    _write(results_dir / e4.EXPORT_NAME, rows)


DEMO_EXPERIMENT = "demo"
DEMO_EXPORT_NAME = "claims_demo.jsonl"


def select_demo(all_runs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Demo runs for the site: the latest clean run per fixture, all from one commit.

    Returns (runs, problems). Any problem means nothing should be written.
    """
    tagged = [r for r in all_runs if r.get("experiment") == DEMO_EXPERIMENT]
    problems: list[str] = []
    if not tagged:
        problems.append('no runs tagged "demo" in the run log')
    dirty = [r["run_id"][:8] for r in tagged if r.get("dirty")]
    if dirty:
        problems.append(f"demo runs from a dirty working tree: {dirty}")
    latest: dict[str, dict[str, Any]] = {}
    for r in sorted(tagged, key=lambda r: r["created_at"]):
        latest[r["fixture_id"]] = r
    runs = list(latest.values())
    shas = sorted({r["git_sha"] for r in runs})
    if len(shas) > 1:
        problems.append(f"demo runs come from more than one commit: {shas}")
    return runs, problems


def export_demo(all_runs: list[dict[str, Any]], results_dir: Path = RESULTS_DIR) -> None:
    """Write claims_demo.jsonl. Exits, writing nothing, on any problem."""
    runs, problems = select_demo(all_runs)
    if problems:
        sys.exit("[error] " + "\n[error] ".join(problems))
    order = e4.load_fixture_ids()
    runs.sort(key=lambda r: order.index(r["fixture_id"]) if r["fixture_id"] in order else 999)
    rows = [{**export_e4_run(r), "labels_stripped": r.get("labels_stripped")} for r in runs]
    _write(results_dir / DEMO_EXPORT_NAME, rows)


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as out:
        out.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    print(f"Wrote {path.name}: {len(rows)} runs, {sum(len(r['claims']) for r in rows)} claims")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export run claims to evals/results/")
    parser.add_argument(
        "--experiment", choices=["e4", "demo"], help="Export E4 or demo runs instead"
    )
    args = parser.parse_args()
    if not RUNS_FILE.exists():
        sys.exit(f"[error] {RUNS_FILE} not found.")
    with RUNS_FILE.open(encoding="utf-8") as f:
        all_runs = [json.loads(line) for line in f if line.strip()]
    if args.experiment == "e4":
        export_e4(all_runs)
        return
    if args.experiment == "demo":
        export_demo(all_runs)
        return
    for experiment, name in EXPORTS.items():
        _write(RESULTS_DIR / name, [export_run(r) for r in select_runs(all_runs, experiment)])


if __name__ == "__main__":
    main()
