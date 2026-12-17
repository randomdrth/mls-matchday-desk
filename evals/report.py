"""Generate evals/results/REPORT.md from eval result files.

Writes the verifier review tables (v1 vs v2 on dev, v2 on held-out), the E3
mutation table and the known blind spots. E4, E5, E2, E6 tables will be added
in step 10 when those experiments have run.

Reads only committed files in evals/results/. The claims_*.jsonl files come from
evals/export_claims.py. mutation_v1.json is a copy of mutation.json at 44528f8.

Usage:
  uv run python evals/report.py
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).parent.parent
RESULTS_DIR = REPO / "evals" / "results"
REPORT_PATH = RESULTS_DIR / "REPORT.md"

# The v1 review matched statuses by claim id. Three flagged claims shared an id with a
# later claim that passed, so mutation_v1.json counts them as verified.
V1_FLAGS_MISSED_BY_ID = 3

OPERATORS = ["NUMBER", "NAME", "CONTEXT", "CITATION", "UNSUPPORTED", "TEAM_SWAP", "NUMBER_SWAP"]

NOTES = {
    "CONTEXT": (
        "window swaps are only partly expected to be caught (see MUTATIONS.md); "
        'every "at home" to "away from home" swap was missed, though a catch is expected '
        "on HOME_AWAY_RECORD claims"
    ),
    "TEAM_SWAP": "both names are fixture teams, so the NAME check passes",
    "NUMBER_SWAP": "both numbers are in the cited facts, so the NUMBER check passes",
}


def _load_mutation(name: str = "mutation.json") -> dict | None:
    p = RESULTS_DIR / name
    if not p.exists():
        return None
    return json.loads(p.read_text())


def _mutation_table(data: dict) -> str:
    ops = data["operators"]
    bs = data["base_stats"]
    det = data.get("determinism_check", {})
    lines: list[str] = []
    lines.append("## E3 Verifier mutation recall (v2, dev set)")
    lines.append("")
    lines.append(
        f"Base pool: {bs['verified_claims']} VERIFIED claims from "
        f"{bs['total_runs']} runs ({bs['total_claims']} total claims)."
    )
    nd = det.get("nondeterministic_claims", 0)
    nv = bs["verified_claims"]
    lines.append("")
    lines.append(
        f"Determinism: {nd} of {nv} verified claims changed status when re-verified unchanged."
    )
    number = ops["NUMBER"]
    lines.append("")
    lines.append(
        f"Collisions: for {number['n_collisions']} of {number['n_applied']} NUMBER mutations, "
        "the first replacement tried was already in the cited facts, so a later one was used."
    )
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
            note = f"{s.get('n_collisions', 0)} collisions"
        lines.append(f"| {op} | {n} | {caught} | {recall:.1%} | {typed:.1%} | {note} |")
    return "\n".join(lines)


def _read_csv(name: str) -> list[dict[str, str]]:
    with (RESULTS_DIR / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _claims_base(name: str) -> dict[str, int]:
    """Run and claim totals from an exported claims file."""
    with (RESULTS_DIR / name).open(encoding="utf-8") as f:
        runs = [json.loads(line) for line in f]
    statuses = [c["verification"]["status"] for r in runs for c in r["claims"]]
    return {
        "total_runs": len(runs),
        "total_claims": len(statuses),
        "verified_claims": statuses.count("VERIFIED"),
    }


def _review_stats(
    total_claims: int,
    expected_flags: int,
    flagged: list[dict[str, str]],
    sample: list[dict[str, str]],
    label: str,
) -> dict[str, int]:
    """Count review labels in one label column. Exits on unlabeled or inconsistent rows."""
    if len(flagged) != expected_flags:
        sys.exit(f"[error] {len(flagged)} flagged rows, expected {expected_flags}.")
    f = Counter(r[label] for r in flagged)
    s = Counter(r[label] for r in sample)
    if set(f) - {"FP", "TP", "TP_MINOR"} or set(s) - {"OK", "MISS", "MISS_MINOR", "CHECK"}:
        sys.exit(f"[error] missing or unknown {label} values: {dict(f)} {dict(s)}")
    return {
        "claims": total_claims,
        "flags": len(flagged),
        "false": f["FP"],
        "real": f["TP"],
        "minor": f["TP_MINOR"],
        "sample": len(sample),
        "miss": s["MISS"],
        "miss_minor": s["MISS_MINOR"],
        "check": s["CHECK"],
    }


def _review_row(name: str, label: str, s: dict[str, int]) -> str:
    misses = s["miss"] + s["miss_minor"]
    detail = f"{s['miss']} wrong, {s['miss_minor']} unsupported"
    if s["check"]:
        detail += f", {s['check']} unresolved"
    return (
        f"| {name} | {label} | {s['claims']} | {s['flags']} | {s['false']} | {s['real']} "
        f"| {s['minor']} | {misses} of {s['sample']} ({detail}) |"
    )


REVIEW_HEADER = [
    "| Verifier | Labels | Total claims | Flags | False flags | Real errors "
    "| Unsupported additions | Sampled misses |",
    "|---|---|---|---|---|---|---|---|",
]


def _review_section(v1_mut: dict, v2_mut: dict) -> str:
    v1_base = v1_mut["base_stats"]
    v2_base = _claims_base("claims_dev_v2.jsonl")
    held = _claims_base("claims_heldout_v2.jsonl")
    if any(v2_base[k] != v2_mut["base_stats"][k] for k in v2_base):
        sys.exit("[error] claims_dev_v2.jsonl does not match the base pool in mutation.json.")
    v1_by_id = v1_base["total_claims"] - v1_base["verified_claims"]
    v1_passed = v1_base["verified_claims"] - V1_FLAGS_MISSED_BY_ID
    v1 = _review_stats(
        v1_base["total_claims"],
        v1_by_id + V1_FLAGS_MISSED_BY_ID,
        _read_csv("review_flagged_v1.csv"),
        _read_csv("review_sample_v1.csv"),
        "claude_label",
    )
    v2 = _review_stats(
        v2_base["total_claims"],
        v2_base["total_claims"] - v2_base["verified_claims"],
        _read_csv("review_flagged.csv"),
        _read_csv("review_sample.csv"),
        "human_label",
    )
    ho = _review_stats(
        held["total_claims"],
        held["total_claims"] - held["verified_claims"],
        _read_csv("review_flagged_heldout.csv"),
        _read_csv("review_sample_heldout.csv"),
        "human_label",
    )
    lucky = sum("wrong reason" in r["claude_note"] for r in _read_csv("review_flagged.csv"))
    return "\n".join(
        [
            "## Verifier review",
            "",
            "Every flagged claim was labeled, plus a random sample of claims that passed.",
            "",
            "- False flag: the claim is fine and should have passed.",
            "- Real error: the claim contradicts its cited facts.",
            "- Unsupported addition: the claim adds scope its cited facts do not state, "
            'such as "in the 2026 season" on a streak.',
            "- Sampled miss: a claim in the passed sample that should have been flagged.",
            "",
            "Labels: v2 uses `human_label`. An LLM drafted those labels and the author "
            "confirmed them. v1 uses `claude_label`. v1 labels are LLM-drafted and not confirmed, "
            "except four rows the author confirmed: the Cuypers example and the "
            f"{V1_FLAGS_MISSED_BY_ID} flags added later (see below).",
            "",
            "### v1 vs v2, dev set",
            "",
            *REVIEW_HEADER,
            _review_row("v1", "claude_label (not confirmed, except four rows)", v1),
            _review_row("v2", "human_label (confirmed)", v2),
            "",
            "v1 and v2 were scored on separate drafts of the same 20 fixtures, so the claims "
            "differ. v2 was built after reviewing v1 flags on this set. The held-out set is "
            "the fairer test.",
            "",
            f"v1 was originally counted by claim id and showed {v1_by_id} flags. Some drafts "
            f"repeat a claim id, which hid {V1_FLAGS_MISSED_BY_ID} flagged claims. Counted by "
            f"position, v1 has {v1['flags']} flags. The author labeled the added "
            f"{V1_FLAGS_MISSED_BY_ID}: 2 false flags and 1 unsupported addition. The v2 counts "
            "are not affected.",
            "",
            f"{lucky} of the {v2['real']} v2 real errors was flagged for an unrelated reason: "
            'the word "first" in "first half" was read as the number 1.',
            "",
            "### v2, held-out set",
            "",
            *REVIEW_HEADER,
            _review_row("v2", "human_label (confirmed)", ho),
            "",
            "### Sample sizes",
            "",
            "| Set | Fixtures | Runs | Total claims | Flags labeled | Passed claims sampled |",
            "|---|---|---|---|---|---|",
            f"| v1 dev | 20 | {v1_base['total_runs']} | {v1['claims']} | {v1['flags']} "
            f"| {v1['sample']} of {v1_passed} |",
            f"| v2 dev | 20 | {v2_base['total_runs']} | {v2['claims']} | {v2['flags']} "
            f"| {v2['sample']} of {v2_base['verified_claims']} |",
            f"| v2 held-out | 10 | {held['total_runs']} | {ho['claims']} | {ho['flags']} "
            f"| {ho['sample']} of {held['verified_claims']} |",
            "",
            f"The held-out samples are small: {ho['flags']} flags and {ho['sample']} passed "
            "claims. One label changes the picture, so read these as counts, not rates.",
        ]
    )


def _example(rows: list[dict[str, str]], run_prefix: str, claim_id: str) -> dict[str, str]:
    matches = [r for r in rows if r["run_id"].startswith(run_prefix) and r["claim_id"] == claim_id]
    if len(matches) != 1:
        sys.exit(f"[error] expected one review row for {run_prefix} {claim_id}.")
    return matches[0]


def _quote(row: dict[str, str]) -> list[str]:
    return [
        f'- Claim: "{row["claim_text"]}"',
        f'- Cited fact: "{row["cited_fact_texts"]}"',
        f"- Verifier: {row['verifier_status']}"
        + (f" ({row['reasons']})" if row["reasons"] else ""),
    ]


def _blind_spots(data: dict) -> str:
    flagged, sample = (
        _read_csv("review_flagged_heldout.csv"),
        _read_csv("review_sample_heldout.csv"),
    )
    team, num = data["operators"]["TEAM_SWAP"], data["operators"]["NUMBER_SWAP"]
    return "\n".join(
        [
            "## Known blind spots (v2)",
            "",
            "All examples are from the held-out review CSVs. Candidate fixes for v3 "
            "are in the [verifier backlog](../../docs/VERIFIER_BACKLOG.md).",
            "",
            "### Team and number binding",
            "",
            "The verifier checks that each name and number is allowed. It does not check that "
            "they belong together. This example credits Suárez's goals to D.C. United, the "
            "other team in the fixture.",
            "",
            *_quote(_example(sample, "37544620", "C12")),
            "",
            f"The mutation eval shows the same gap: TEAM_SWAP caught {team['caught']} of "
            f"{team['n_applied']}, NUMBER_SWAP caught {num['caught']} of {num['n_applied']}.",
            "",
            "### Unsupported scope",
            "",
            "Scope added to a streak is caught only when it brings in a number the cited facts "
            'lack, usually a year and sometimes a window such as "last 5". "This season" '
            "passes. Both claims below are from the same note.",
            "",
            "Missed, no year:",
            "",
            *_quote(_example(sample, "7f264786", "C02")),
            "",
            "Caught, because of the year:",
            "",
            *_quote(_example(flagged, "7f264786", "C03")),
            "",
            '### "New York time" read as a team',
            "",
            'The NAME check matches "New York" to a team. This is a false flag.',
            "",
            *_quote(_example(flagged, "59f60a79", "C02")),
        ]
    )


def _known_issues() -> str:
    return "\n".join(
        [
            "## Known issues",
            "",
            "- `parse_failures` is unreliable in run records written before the verify-revise "
            "loop was added (records without a `max_revise_rounds` field). It is always 0 there. "
            "The counter was updated on a copy of the agent state, so failures were never "
            "logged. Do not compare it with later runs.",
            "- `token_counts` is too low in run records written before commit 833cc4e, for any "
            "run where a call was retried after a parse error. Only the second call was "
            "recorded. Those records do not show which runs had a retry.",
        ]
    )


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

    mutation_data = _load_mutation()
    mutation_v1 = _load_mutation("mutation_v1.json")
    if mutation_data and mutation_v1:
        sections.append(_review_section(mutation_v1, mutation_data))
        sections.append("")
        sections.append(_mutation_table(mutation_data))
        sections.append("")
        sections.append(_blind_spots(mutation_data))
    else:
        sections.append("## E3 Verifier mutation recall\n\n*(Not yet run.)*")
    sections.append("")

    sections.append(_known_issues())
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
