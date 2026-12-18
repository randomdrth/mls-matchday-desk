"""Generate evals/results/REPORT.md from eval result files.

Writes the E4 model experiment (per evals/EXPERIMENT.md), the verifier review
tables (v1 vs v2 on dev, v2 on held-out), the E3 mutation table and the known
blind spots. E5, E2 and E6 are not yet run.

Reads only committed files in evals/results/. The claims_*.jsonl files come from
evals/export_claims.py. mutation_v1.json is a copy of mutation.json at 44528f8.

Usage:
  uv run python evals/report.py
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter, defaultdict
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


# ---------------------------------------------------------------------------
# E4: does a verify-revise loop let the 4B model match the 9B model?
# Definitions are in evals/EXPERIMENT.md. Nothing here may change them.
# ---------------------------------------------------------------------------

E4_CONDITIONS = ["small_loopoff", "small_loopon", "large_loopoff", "large_loopon"]
E4_SEEDS = [42, 43]
E4_NOTES = 20
E4_STAGES = ["plan", "draft", "revise"]
REJECTED = {"FAILED", "UNSUPPORTED"}
# A citation label such as "F2" written into the claim text.
CITATION_LABEL = re.compile(r"\bF\d+\b")


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _load_e4() -> dict[tuple[str, int], list[dict]]:
    """Runs by (condition, seed). Exits unless every condition and seed has 20 runs."""
    runs: dict[tuple[str, int], list[dict]] = defaultdict(list)
    with (RESULTS_DIR / "claims_e4.jsonl").open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            cond = r["experiment"].removeprefix("e4_").rsplit("_s", 1)[0]
            runs[(cond, r["seed"])].append(r)
    for cond in E4_CONDITIONS:
        for seed in E4_SEEDS:
            if len(runs[(cond, seed)]) != E4_NOTES:
                sys.exit(f"[error] e4 {cond} s{seed}: {len(runs[(cond, seed)])} runs, expected 20.")
    return runs


def _e4_metrics(runs: list[dict]) -> dict:
    """Per-condition metrics for one repeat, as defined in EXPERIMENT.md."""
    statuses = [c["verification"]["status"] for r in runs for c in r["claims"]]
    claims = [c["text"] for r in runs for c in r["claims"]]
    bad = sum(s in REJECTED for s in statuses)
    tokens = {(st, io): 0 for st in E4_STAGES for io in ("in", "out")}
    for r in runs:
        for t in r["token_counts"]:
            tokens[(t["node"], "in")] += t["input_tokens"]
            tokens[(t["node"], "out")] += t["output_tokens"]
    n = len(runs)
    return {
        "claims": len(statuses),
        "bad": bad,
        "err": bad / len(statuses),
        "verified": statuses.count("VERIFIED") / n,
        "drops": sum(v["action"] == "drop" for r in runs for v in r["revisions"]) / n,
        "dup_draft": sum(r["duplicates_removed"][0] for r in runs),
        "dup_revise": sum(sum(r["duplicates_removed"][1:]) for r in runs),
        "parse": sum(r["parse_failures"] for r in runs),
        "rounds": sum(r["rounds_used"] for r in runs) / n,
        "round_dist": Counter(r["rounds_used"] for r in runs),
        "latency": sum(sum(r["node_timings"].values()) for r in runs) / n,
        "tokens": {k: v / n for k, v in tokens.items()},
        "tokens_total": sum(tokens.values()) / n,
        "label_leaks": sum(bool(CITATION_LABEL.search(t)) for t in claims),
    }


def _mean(ms: list[dict], key: str) -> float:
    return sum(m[key] for m in ms) / len(ms)


def _e4_table(metrics: dict[tuple[str, int], dict]) -> list[str]:
    lines = [
        "| Condition | Repeat | Checker error rate | Verified claims/note | Drops/note "
        "| Duplicates removed (draft / revise) | Parse failures | Revise rounds (notes with 0/1/2) "
        "| Latency/note (s) | Plan tokens in/out | Draft tokens in/out | Revise tokens in/out "
        "| Total tokens/note |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for cond in E4_CONDITIONS:
        ms = [metrics[(cond, s)] for s in E4_SEEDS]
        for seed, m in zip(E4_SEEDS, ms):
            d = m["round_dist"]
            tok = " | ".join(
                f"{m['tokens'][(st, 'in')]:.0f} / {m['tokens'][(st, 'out')]:.0f}"
                for st in E4_STAGES
            )
            lines.append(
                f"| {cond} | s{seed} | {_pct(m['err'])} ({m['bad']}/{m['claims']}) "
                f"| {m['verified']:.2f} | {m['drops']:.2f} | {m['dup_draft']} / {m['dup_revise']} "
                f"| {m['parse']} | {m['rounds']:.2f} ({d[0]}/{d[1]}/{d[2]}) | {m['latency']:.1f} "
                f"| {tok} | {m['tokens_total']:.0f} |"
            )
        tok = " | ".join(
            f"{sum(m['tokens'][(st, 'in')] for m in ms) / 2:.0f} / "
            f"{sum(m['tokens'][(st, 'out')] for m in ms) / 2:.0f}"
            for st in E4_STAGES
        )
        lines.append(
            f"| **{cond}** | mean | {_pct(_mean(ms, 'err'))} | {_mean(ms, 'verified'):.2f} "
            f"| {_mean(ms, 'drops'):.2f} "
            f"| {_mean(ms, 'dup_draft'):.1f} / {_mean(ms, 'dup_revise'):.1f} "
            f"| {_mean(ms, 'parse'):.1f} | {_mean(ms, 'rounds'):.2f} | {_mean(ms, 'latency'):.1f} "
            f"| {tok} | {_mean(ms, 'tokens_total'):.0f} |"
        )
    return lines


def _labels(rows: list[dict[str, str]], allowed: set[str], name: str) -> None:
    """Exit unless every row has an allowed human label and each label_group agrees."""
    by_group: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if r["human_label"] not in allowed:
            sys.exit(f"[error] {name}: unknown or missing human_label {r['human_label']!r}.")
        by_group[r["label_group"]].add(r["human_label"])
    if any(len(v) > 1 for v in by_group.values()):
        sys.exit(f"[error] {name}: rows in one label_group have different labels.")


def _distinct(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    """One row per label_group."""
    return {r["label_group"]: r for r in rows}


def _e4_verdict(metrics: dict, fixed: list[dict[str, str]]) -> tuple[list[str], dict]:
    """Apply the EXPERIMENT.md decision table: small_loopon vs large_loopoff."""
    c1 = {}
    c2 = {}
    for s in E4_SEEDS:
        small, large = metrics[("small_loopon", s)], metrics[("large_loopoff", s)]
        c1[s] = small["err"] <= large["err"]
        c2[s] = small["verified"] >= large["verified"] - 1
    fixes = _distinct([r for r in fixed if r["condition"] == "small_loopon"])
    wrong = sum(r["human_label"] in ("MISS", "MISS_MINOR") for r in fixes.values())
    if len(fixes) < 10:
        c3 = "too few fixes to judge"
    else:
        c3 = "holds" if wrong <= len(fixes) / 10 else "fails"
    c12 = all(c1.values()) and all(c2.values())
    if not c12:
        overall = "does not match"
    else:
        overall = {
            "holds": "match",
            "fails": "does not match",
            "too few fixes to judge": "inconclusive on truth",
        }[c3]

    def yn(b: bool) -> str:
        return "holds" if b else "fails"

    lines = [
        "| Condition | s42 | s43 | Result |",
        "|---|---|---|---|",
    ]
    for label, c, key, fmt in [
        ("1. Checker error rate no higher", c1, "err", _pct),
        ("2. Verified claims/note at most 1 lower", c2, "verified", lambda x: f"{x:.2f}"),
    ]:
        cells = [
            f"{fmt(metrics[('small_loopon', s)][key])} vs "
            f"{fmt(metrics[('large_loopoff', s)][key])}: "
            f"{yn(c[s])}"
            for s in E4_SEEDS
        ]
        lines.append(f"| {label} | {cells[0]} | {cells[1]} | {yn(all(c.values()))} |")
    lines.append(
        f"| 3. At most 1 in 10 distinct loop fixes labeled MISS or MISS_MINOR "
        f"| pooled | pooled | {wrong} of {len(fixes)} distinct fixes: {c3} |"
    )
    lines += ["", f"**Pre-registered result: {overall}.**"]
    return lines, {"overall": overall, "fixes": len(fixes), "wrong": wrong}


def _draft_texts(run: dict) -> list[str]:
    """The round 0 draft of a run, rebuilt by undoing its revisions."""
    texts = {c["claim_id"]: c["text"] for c in run["claims"]}
    for v in sorted(run["revisions"], key=lambda v: -v["round"]):
        if v["before"] is not None:
            texts[v["claim_id"]] = v["before"]["text"]
    return sorted(texts.values())


def _loop_outcomes(run: dict) -> Counter:
    """Outcome of every claim rejected in the draft of a loop-on run."""
    final = {c["claim_id"]: c["verification"]["status"] for c in run["claims"]}
    rejected = {
        v["claim_id"]: v
        for v in run["revisions"]
        if v["round"] == 1 and v["status_before"] in REJECTED
    }
    out: Counter = Counter()
    for cid in rejected:
        events = [v for v in run["revisions"] if v["claim_id"] == cid]
        if any(v["action"] == "drop" for v in events):
            out["dropped"] += 1
        elif any(v["duplicate_of"] for v in events):
            out["duplicate"] += 1
        elif final.get(cid) == "VERIFIED":
            out["fixed"] += 1
        else:
            out["still failing"] += 1
    r0 = run["round_counts"][0]
    if sum(out.values()) != r0["failed"] + r0["unsupported"]:
        sys.exit(
            f"[error] run {run['run_id'][:8]}: loop outcomes do not add up to draft rejections."
        )
    return out


def _e4_loop(runs: dict, fixed: list[dict[str, str]], flagged: list[dict[str, str]]) -> list[str]:
    flag_label = {r["original_text"]: r["human_label"] for r in flagged}
    lines = [
        "### What the loop did",
        "",
        "Outcome of every claim the checker rejected in a loop-on draft. A fix is a claim that is "
        "VERIFIED at the end. Error rates compare round 0 with the last round of the same runs.",
        "",
        "| Condition | Repeat | Rejected in draft | Fixed | Dropped | Duplicate | Still failing "
        "| Error rate, round 0 | Error rate, last round |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for cond in ("small_loopon", "large_loopon"):
        for s in E4_SEEDS:
            out: Counter = Counter()
            before = after = total0 = total_last = 0
            for r in runs[(cond, s)]:
                out += _loop_outcomes(r)
                first, last = r["round_counts"][0], r["round_counts"][-1]
                before += first["failed"] + first["unsupported"]
                after += last["failed"] + last["unsupported"]
                total0 += first["verified"] + first["failed"] + first["unsupported"]
                total_last += last["verified"] + last["failed"] + last["unsupported"]
            lines.append(
                f"| {cond} | s{s} | {sum(out.values())} | {out['fixed']} | {out['dropped']} "
                f"| {out['duplicate']} | {out['still failing']} "
                f"| {_pct(before / total0)} ({before}/{total0}) "
                f"| {_pct(after / total_last)} ({after}/{total_last}) |"
            )

    # Distinct fixes, as labeled in review_e4_fixed.csv
    fixes = _distinct(fixed)
    ok = [r for r in fixes.values() if r["human_label"] == "OK"]
    ff = [r for r in ok if flag_label.get(r["original_text"]) == "FP"]
    ny = [r for r in ff if "New York" in r["reason_before"]]
    not_ok = [r for r in fixes.values() if r["human_label"] != "OK"]
    lines += [
        "",
        f"- **Fixes:** {len(fixed)} fix rows, {len(fixes)} distinct "
        f"(rows with the same `label_group` are one fix). {len(ok)} are labeled OK. "
        f'{len(ny)} of those are rewrites of "New York time" false flags: the original claim '
        f"was correct, and so is the rewrite. {len(not_ok)} "
        f"{'is' if len(not_ok) == 1 else 'are'} labeled "
        + ", ".join(sorted({r["human_label"] for r in not_ok}))
        + ": the model removed the year the checker detects but kept a season scope the "
        "facts do not state (backlog item 6).",
    ]

    drops = [
        (cond, s, v)
        for cond in ("small_loopon", "large_loopon")
        for s in E4_SEEDS
        for r in runs[(cond, s)]
        for v in r["revisions"]
        if v["action"] == "drop"
    ]
    drop_labels = Counter(flag_label.get(v["before"]["text"], "unlabeled") for _, _, v in drops)
    lines += [
        f"- **Drops:** {len(drops)}. Each dropped claim also appears, word for word, as a flagged "
        "claim in a loop-off run, so it carries that label: "
        + ", ".join(f"{n} {k}" for k, n in sorted(drop_labels.items()))
        + ". The loop deleted "
        f"{drop_labels['FP']} correct claims because of checker false flags.",
        "",
        "| Condition | Repeat | Claim | Checker reason | Label |",
        "|---|---|---|---|---|",
    ]
    for cond, s, v in drops:
        lines.append(
            f"| {cond} | s{s} | {v['before']['text']} | {v['reason_before']} "
            f"| {flag_label.get(v['before']['text'], 'unlabeled')} |"
        )

    # Do loop-off and loop-on drafts match?
    lines += [
        "",
        "Drafts that match between loop off and loop on (same model, seed and fixture; "
        "round 0 draft rebuilt from the revision log):",
        "",
        "| Model | s42 | s43 |",
        "|---|---|---|",
    ]
    for model in ("small", "large"):
        cells = []
        for s in E4_SEEDS:
            off = {r["fixture_id"]: _draft_texts(r) for r in runs[(f"{model}_loopoff", s)]}
            same = sum(
                off[r["fixture_id"]] == _draft_texts(r) for r in runs[(f"{model}_loopon", s)]
            )
            cells.append(f"{same} of {E4_NOTES}")
        lines.append(f"| {model} | {cells[0]} | {cells[1]} |")
    return lines


def _e4_labels(
    fixed: list[dict[str, str]], flagged: list[dict[str, str]], sample: list[dict[str, str]]
) -> list[str]:
    lines = [
        "### Labels",
        "",
        "Labels were drafted by an LLM and confirmed by the author, who could see the condition. "
        "Rows with the same `label_group` share one final claim and are counted once where "
        'marked "distinct".',
        "",
        "| File | Condition | Rows | Labels (rows) |",
        "|---|---|---|---|",
    ]
    for name, rows in [("flagged", flagged), ("sample", sample)]:
        for cond in E4_CONDITIONS:
            rs = [r for r in rows if r["condition"] == cond]
            c = Counter(r["human_label"] for r in rs)
            labels = ", ".join(f"{k} {n}" for k, n in sorted(c.items())) or "none"
            lines.append(f"| review_e4_{name}.csv | {cond} | {len(rs)} | {labels} |")

    minor = [
        r
        for rows in (fixed, flagged, sample)
        for r in rows
        if r["human_label"] in ("MISS_MINOR", "TP_MINOR")
    ]
    minor_true = sum(r["true_in_data"] == "yes" for r in minor)
    real = {
        (name, r["label_group"]): r
        for name, rows in [("fixed", fixed), ("flagged", flagged), ("sample", sample)]
        for r in rows
        if r["human_label"] in ("MISS", "TP")
    }
    lines += [
        "",
        f"- **Unsupported additions** (MISS_MINOR, TP_MINOR): {len(minor)} rows in the three "
        f"files. {minor_true} of {len(minor)} are true in the match data (`true_in_data`): "
        "the claims add something the cited facts do not state, such as a season scope or "
        '"leads the team", but the addition is correct.',
        f"- **Real errors** (MISS, TP): {len(real)} distinct.",
    ]
    for r in real.values():
        text = r["revised_text"] or r["original_text"]
        lines.append(f'  - {r["condition"]}: "{text}" ({r["claude_note"]})')
    lines.append(
        "- The sample covers 10 VERIFIED claims per condition. It is too small to compare "
        "conditions and is descriptive only."
    )
    return lines


def _e4_section() -> str:
    runs = _load_e4()
    metrics = {k: _e4_metrics(v) for k, v in runs.items()}
    fixed = _read_csv("review_e4_fixed.csv")
    flagged = _read_csv("review_e4_flagged.csv")
    sample = _read_csv("review_e4_sample.csv")
    _labels(fixed, {"OK", "MISS", "MISS_MINOR"}, "review_e4_fixed.csv")
    _labels(flagged, {"TP", "TP_MINOR", "FP"}, "review_e4_flagged.csv")
    _labels(sample, {"OK", "MISS", "MISS_MINOR"}, "review_e4_sample.csv")

    verdict_lines, v = _e4_verdict(metrics, fixed)

    def tot(cond: str) -> float:
        return _mean([metrics[(cond, s)] for s in E4_SEEDS], "tokens_total")

    extra = tot("small_loopon") / tot("large_loopoff") - 1
    leaks = {
        cond: [metrics[(cond, s)]["label_leaks"] / metrics[(cond, s)]["claims"] for s in E4_SEEDS]
        for cond in E4_CONDITIONS
    }
    large_leaks = leaks["large_loopoff"] + leaks["large_loopon"]

    lines = [
        "## E4 Model experiment (2x2)",
        "",
        "Does a verify-revise loop let the 4B model (`qwen3.5:4b`) match the 9B model "
        "(`qwen3.5:9b`)? Design, metrics and the decision table were committed before any run: "
        "[EXPERIMENT.md](../EXPERIMENT.md). 20 fixtures, 4 conditions, 2 repeats (seeds 42 and "
        "43), 160 runs, temperature 0, no human review. Source: `claims_e4.jsonl` and "
        "`review_e4_*.csv`.",
        "",
        "### Verdict: small with the loop vs large without it",
        "",
        *verdict_lines,
        "",
        f"With the loop, the 4B model matched the 9B model on the checker's error rate and "
        f"verified claims per note in both repeats, using {_pct(extra)} more tokens per note "
        f"({tot('small_loopon'):.0f} vs {tot('large_loopoff'):.0f}). Only {v['fixes']} distinct "
        "loop fixes exist, fewer than the 10 needed to judge condition 3, so the experiment "
        "cannot say whether the loop's changes made the notes more true.",
        "",
        "### Per-condition results",
        "",
        "Means are over the two repeats. Latency is the mean of summed node timings per note. "
        "Tokens are means per note; revise tokens average over all 20 notes.",
        "",
        *_e4_table(metrics),
        "",
        "- Latency comes from one laptop and varies with heat. All s43 runs came after all s42 "
        "runs, in reverse condition order (s42: small first; s43: large first). From s42 to s43, "
        + ", ".join(
            f"{c} {metrics[(c, 43)]['latency'] - metrics[(c, 42)]['latency']:+.1f} s"
            for c in E4_CONDITIONS
        )
        + ". Latency differences between conditions are not a reliable model comparison.",
        f'- The 9B model wrote citation labels such as "F2" into the claim text in '
        f"{_pct(min(large_leaks))} to {_pct(max(large_leaks))} of its claims per condition and "
        f"repeat. The 4B model did so in at most "
        f"{_pct(max(leaks['small_loopoff'] + leaks['small_loopon']))} of its claims. "
        "The checker passes these claims (backlog item 10).",
        "",
        *_e4_loop(runs, fixed, flagged),
        "",
        *_e4_labels(fixed, flagged, sample),
    ]
    return "\n".join(lines)


def build_report() -> str:
    sections: list[str] = []
    sections.append("# MLS Matchday Desk: Eval Results")
    sections.append("")

    # E4 first (per SPEC 9.3)
    sections.append(_e4_section())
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
