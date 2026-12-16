"""Generate evals/results/REPORT.md from eval result files.

Currently writes the E3 mutation table. E4, E5, E2, E6 tables will be added
in step 10 when those experiments have run.

Usage:
  uv run python evals/report.py
"""

from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).parent.parent
RESULTS_DIR = REPO / "evals" / "results"
REPORT_PATH = RESULTS_DIR / "REPORT.md"

OPERATORS = ["NUMBER", "NAME", "CONTEXT", "CITATION", "UNSUPPORTED", "TEAM_SWAP", "NUMBER_SWAP"]

NOTES = {
    "CONTEXT": "50% recall because only some sub-types fire (all-time, sole+tied, home/away, partial window); TEAM_SWAP sub-type rarely caught",  # noqa: E501
    "TEAM_SWAP": "both swapped names are fixture teams; NAME check allows both; documented limitation",  # noqa: E501
    "NUMBER_SWAP": "both numbers remain in cited facts; set-membership check passes; documented limitation",  # noqa: E501
}


def _load_mutation() -> dict | None:
    p = RESULTS_DIR / "mutation.json"
    if not p.exists():
        return None
    return json.loads(p.read_text())


def _mutation_table(data: dict) -> str:
    ops = data["operators"]
    bs = data["base_stats"]
    det = data.get("determinism_check", {})
    lines: list[str] = []
    lines.append("## E3 Verifier mutation recall")
    lines.append("")
    lines.append(
        f"Base pool: {bs['verified_claims']} VERIFIED claims from "
        f"{bs['total_runs']} runs ({bs['total_claims']} total claims)."
    )
    nd = det.get("nondeterministic_claims", 0)
    nv = bs["verified_claims"]
    lines.append(f"Determinism check: {nd} non-deterministic / {nv} verified.")
    lines.append("")
    lines.append("| Operator | N | Caught | Recall | Typed recall | Notes |")
    lines.append("|---|---|---|---|---|---|")
    for op in OPERATORS:
        s = ops.get(op, {})
        n = s.get("n_applied", 0)
        caught = s.get("caught", 0)
        recall = s.get("recall", 0.0)
        typed = s.get("typed_recall", 0.0)
        note = NOTES.get(op, "")
        if op == "NUMBER":
            nc = s.get("n_collisions", 0)
            if nc:
                note = f"{nc} first-replacement collisions"
        lines.append(f"| {op} | {n} | {caught} | {recall:.1%} | {typed:.1%} | {note} |")
    return "\n".join(lines)


def _e4_placeholder() -> str:
    return "\n".join(
        [
            "## E4 Model experiment (2x2)",
            "",
            "*(Not yet run. Will be populated in step 10.)*",
            "",
            "| Model | Loop | Error rate | Verified claims/note |"
            " Parse failures | Latency/note | Tokens/note |",
            "|---|---|---|---|---|---|---|",
        ]
    )


def build_report() -> str:
    sections: list[str] = []
    sections.append("# MLS Matchday Desk: Eval Results")
    sections.append("")

    # E4 first (per SPEC 9.3), placeholder for now
    sections.append(_e4_placeholder())
    sections.append("")

    # E3
    mutation_data = _load_mutation()
    if mutation_data:
        sections.append(_mutation_table(mutation_data))
    else:
        sections.append("## E3 Verifier mutation recall\n\n*(Not yet run.)*")
    sections.append("")

    sections.append("## E5 Error attribution by stage\n\n*(Not yet run.)*")
    sections.append("")
    sections.append("## E2 Golden Q&A\n\n*(Not yet run.)*")
    sections.append("")
    sections.append("## E6 Retrieval check\n\n*(Not yet run.)*")

    return "\n".join(sections) + "\n"


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    report = build_report()
    REPORT_PATH.write_text(report, encoding="utf-8")
    print(f"Wrote {REPORT_PATH}")


if __name__ == "__main__":
    main()
