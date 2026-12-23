"""Numbers for the results and overview pages.

Every number comes from the same functions evals/report.py uses to write REPORT.md, loaded
from the repo being built. The site never computes a metric its own way.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any


def load_report_module(root: Path) -> ModuleType:
    path = root / "evals" / "report.py"
    spec = importlib.util.spec_from_file_location("matchday_site_report", path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _review(rep: ModuleType) -> dict[str, Any]:
    """v1 dev, v2 dev and v2 held-out review counts, as in report._review_section."""
    v1_mut = rep._load_mutation("mutation_v1.json")
    v2_mut = rep._load_mutation()
    v1_base = v1_mut["base_stats"]
    v2_base = rep._claims_base("claims_dev_v2.jsonl")
    held = rep._claims_base("claims_heldout_v2.jsonl")
    if any(v2_base[k] != v2_mut["base_stats"][k] for k in v2_base):
        raise ValueError("claims_dev_v2.jsonl does not match the base pool in mutation.json")
    v1 = rep._review_stats(
        v1_base["total_claims"],
        v1_base["total_claims"] - v1_base["verified_claims"] + rep.V1_FLAGS_MISSED_BY_ID,
        rep._read_csv("review_flagged_v1.csv"),
        rep._read_csv("review_sample_v1.csv"),
        "claude_label",
    )
    v2 = rep._review_stats(
        v2_base["total_claims"],
        v2_base["total_claims"] - v2_base["verified_claims"],
        rep._read_csv("review_flagged.csv"),
        rep._read_csv("review_sample.csv"),
        "human_label",
    )
    ho = rep._review_stats(
        held["total_claims"],
        held["total_claims"] - held["verified_claims"],
        rep._read_csv("review_flagged_heldout.csv"),
        rep._read_csv("review_sample_heldout.csv"),
        "human_label",
    )
    return {"v1_dev": v1, "v2_dev": v2, "v2_heldout": ho}


MUTATION_LABELS = {
    "NUMBER": "Wrong number",
    "NAME": "Wrong name",
    "CONTEXT": "Wrong context",
    "CITATION": "Wrong citation",
    "UNSUPPORTED": "No citation",
    "TEAM_SWAP": "Swapped teams",
    "NUMBER_SWAP": "Swapped numbers",
}


def _mutation(rep: ModuleType) -> list[dict[str, Any]]:
    ops = rep._load_mutation()["operators"]
    rows = []
    for op in rep.OPERATORS:
        s = ops[op]
        rows.append(
            {
                "op": op,
                "label": MUTATION_LABELS[op],
                "n": s["n_applied"],
                "caught": s["caught"],
                "recall": s["recall"],
                "recall_label": pct(s["recall"]),
            }
        )
    return rows


def _e4(rep: ModuleType) -> dict[str, Any]:
    runs = rep._load_e4()
    metrics = {k: rep._e4_metrics(v) for k, v in runs.items()}
    fixed = rep._read_csv("review_e4_fixed.csv")
    _, verdict = rep._e4_verdict(metrics, fixed)
    conds = []
    for c in rep.E4_CONDITIONS:
        ms = [metrics[(c, s)] for s in rep.E4_SEEDS]
        stage_tokens = {
            st: sum(m["tokens"][(st, io)] for m in ms for io in ("in", "out")) / len(ms)
            for st in rep.E4_STAGES
        }
        conds.append(
            {
                "id": c,
                "repeats": [
                    {
                        "seed": s,
                        "err": m["err"],
                        "err_label": pct(m["err"]),
                        "bad": m["bad"],
                        "claims": m["claims"],
                    }
                    for s, m in zip(rep.E4_SEEDS, ms)
                ],
                "err_mean": rep._mean(ms, "err"),
                "err_mean_label": pct(rep._mean(ms, "err")),
                "verified_mean": f"{rep._mean(ms, 'verified'):.2f}",
                "tokens_total": rep._mean(ms, "tokens_total"),
                "tokens_total_label": f"{rep._mean(ms, 'tokens_total'):.0f}",
                "stage_tokens": stage_tokens,
                # Same rounding as the REPORT.md table: mean in / mean out per stage.
                "stage_labels": {
                    st: f"{sum(m['tokens'][(st, 'in')] for m in ms) / len(ms):.0f} / "
                    f"{sum(m['tokens'][(st, 'out')] for m in ms) / len(ms):.0f}"
                    for st in rep.E4_STAGES
                },
            }
        )
    by_id = {c["id"]: c for c in conds}
    extra = by_id["small_loopon"]["tokens_total"] / by_id["large_loopoff"]["tokens_total"] - 1

    # Within-run loop effect: round 0 vs last round of the same runs (report._e4_loop).
    loop_rows = []
    for c in ("small_loopon", "large_loopon"):
        for s in rep.E4_SEEDS:
            before = after = total0 = total_last = 0
            for r in runs[(c, s)]:
                first, last = r["round_counts"][0], r["round_counts"][-1]
                before += first["failed"] + first["unsupported"]
                after += last["failed"] + last["unsupported"]
                total0 += first["verified"] + first["failed"] + first["unsupported"]
                total_last += last["verified"] + last["failed"] + last["unsupported"]
            loop_rows.append(
                {
                    "condition": c,
                    "seed": s,
                    "before": before / total0,
                    "after": after / total_last,
                    "before_label": f"{pct(before / total0)} ({before}/{total0})",
                    "after_label": f"{pct(after / total_last)} ({after}/{total_last})",
                }
            )
    # Fix and drop counts, computed as in report._e4_loop.
    flagged = rep._read_csv("review_e4_flagged.csv")
    flag_label = {r["original_text"]: r["human_label"] for r in flagged}
    fixes = rep._distinct(fixed)
    ny_fixes = sum(
        r["human_label"] == "OK"
        and flag_label.get(r["original_text"]) == "FP"
        and "New York" in r["reason_before"]
        for r in fixes.values()
    )
    drops = [
        v
        for c in ("small_loopon", "large_loopon")
        for s in rep.E4_SEEDS
        for r in runs[(c, s)]
        for v in r["revisions"]
        if v["action"] == "drop"
    ]
    fp_drops = sum(flag_label.get(v["before"]["text"]) == "FP" for v in drops)
    return {
        "fixes": len(fixes),
        "ny_fixes": ny_fixes,
        "drops": len(drops),
        "fp_drops": fp_drops,
        "conditions": conds,
        "extra_tokens": extra,
        "extra_tokens_label": f"+{pct(extra)}",
        "verdict": verdict,
        "loop": loop_rows,
    }


def _row(rows: list[dict[str, str]], run_prefix: str, claim_id: str) -> dict[str, str]:
    m = [r for r in rows if r["run_id"].startswith(run_prefix) and r["claim_id"] == claim_id]
    if len(m) != 1:
        raise ValueError(f"expected one review row for {run_prefix} {claim_id}, found {len(m)}")
    return m[0]


def _claim_from_jsonl(path: Path, run_prefix: str, claim_id: str) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r["run_id"].startswith(run_prefix):
                for c in r["claims"]:
                    if c["claim_id"] == claim_id:
                        return c
    raise ValueError(f"claim {run_prefix} {claim_id} not found in {path.name}")


LABEL_NAMES = {
    "MISS": "Real error the checker missed (MISS)",
    "MISS_MINOR": "Minor error the checker missed (MISS_MINOR)",
    "TP": "Real error, flagged (TP)",
    "FP": "False flag (FP)",
}


def _gallery(rep: ModuleType, results_dir: Path) -> list[dict[str, Any]]:
    suarez = _row(rep._read_csv("review_sample_heldout.csv"), "37544620", "C12")
    austin = _claim_from_jsonl(results_dir / "claims_dev_v2.jsonl", "23a46b3b", "C9")
    houston = [
        r
        for r in rep._read_csv("review_e4_flagged.csv")
        if r["original_text"].startswith("Houston Dynamo FC has gone 0 wins")
    ]
    if len({r["label_group"] for r in houston}) != 1:
        raise ValueError("expected one Houston label group in review_e4_flagged.csv")
    h = houston[0]
    demo = _row(rep._read_csv("review_demo.csv"), "e05a2959", "C02")
    return [
        {
            "title": "Suárez credited to the other team",
            "claim": suarez["claim_text"],
            "facts": suarez["cited_fact_texts"].split(" | "),
            "status": suarez["verifier_status"],
            "reason": suarez["reasons"],
            "label": LABEL_NAMES[suarez["human_label"]],
            "label_source": "human_label in review_sample_heldout.csv, run 37544620, claim C12",
            "why": "The fact is about Inter Miami. D.C. United plays in this match, so the "
            "name check passes: the checker does not link a player to a club.",
        },
        {
            "title": 'Austin FC "lost all 4"',
            "claim": austin["text"],
            "facts": [f["text"] for f in austin["cited_facts"]],
            "status": austin["verification"]["status"],
            "reason": austin["verification"]["reason"],
            "label": "Real error the checker missed, confirmed by the author",
            "label_source": "no review CSV row; confirmed in docs/VERIFIER_BACKLOG.md item 5 "
            "(claims_dev_v2.jsonl, run 23a46b3b, claim C9)",
            "why": "Austin lost 2 and drew 2 of those 4. The checker only confirms that 4 "
            "appears in a fact (4 away matches); it does not check what was counted.",
        },
        {
            "title": "Houston team record built from player facts",
            "claim": h["original_text"],
            "facts": h["original_cited_facts"].split(" | "),
            "status": h["status_before"],
            "reason": h["reason_before"],
            "label": LABEL_NAMES[h["human_label"]],
            "label_source": f"human_label in review_e4_flagged.csv, run {h['run_id'][:8]}",
            "why": "Flagged only because 0 and 20 are not in the facts. 16 passed: it is "
            "Guilherme's goal total, used as the team's goals.",
        },
        {
            "title": 'Charlotte and Toronto "winless" this season',
            "claim": demo["original_text"],
            "facts": demo["original_cited_facts"].split(" | "),
            "status": demo["status_before"],
            "reason": demo["reason_before"],
            "label": LABEL_NAMES[demo["human_label"]],
            "label_source": "human_label in review_demo.csv, run e05a2959, claim C02. "
            "From a targeted check of demo claims likely to be wrong, not a random sample",
            "why": "Both teams are on winless runs (Toronto 6 matches, Charlotte 5), not "
            'winless all season. The checker does not judge what words like "winless" mean, '
            "and the only number in the claim, 2026, is in the facts.",
        },
    ]


def build_results(root: Path) -> dict[str, Any]:
    rep = load_report_module(root)
    results_dir = root / "evals" / "results"
    flagged_e4 = rep._read_csv("review_e4_flagged.csv")
    caught = [r for r in flagged_e4 if r["original_text"].startswith("Toronto FC has gone 6")]
    if not caught or caught[0]["human_label"] != "TP":
        raise ValueError("overview example (Toronto FC, 6 matches) not found as TP")
    return {
        "review": _review(rep),
        "mutation": _mutation(rep),
        "e4": _e4(rep),
        "gallery": _gallery(rep, results_dir),
        "caught_example": {
            "claim": caught[0]["original_text"],
            "facts": caught[0]["original_cited_facts"].split(" | "),
            "reason": caught[0]["reason_before"],
            "condition": caught[0]["condition"],
            "run": caught[0]["run_id"][:8],
            "label": LABEL_NAMES["TP"],
        },
    }
