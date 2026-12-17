# E4: does a verify-revise loop let the 4B model match the 9B model?

This design was committed before any E4 run. Do not change it after the first run. If something here turns out to be wrong, record the problem and the date in a new section at the end and leave the original text.

## Design

| Item | Value |
|---|---|
| Fixtures | 20 in `evals/fixtures_experiment.json`: 2026 regular season, both teams with at least 8 earlier 2026 games, sampled with seed 44 |
| Excluded fixtures | All 31 in `evals/fixtures.json` (which includes the three 9c smoke-test fixtures) and `evals/fixtures_heldout.json` |
| Models | small = `qwen3.5:4b`, large = `qwen3.5:9b`, local Ollama |
| Conditions | {small, large} x {loop off, loop on} |
| Repeats | 2 per condition, model seeds 42 and 43 |
| Runs | 20 x 4 x 2 = 160 |
| Fixed settings | temperature 0, `MODEL_THINK=false`, `NUM_CTX=8192`, `MAX_REVISE_ROUNDS=2`, no human review, tools through the MCP server |
| Tags | `e4_{small,large}_{loopoff,loopon}_s{42,43}` |
| Run order | s42: small off, small on, large off, large on. s43: the reverse, to balance slowdown from heat |

All runs must come from one clean commit with the same settings. `run_experiment.py` refuses to start otherwise, and `export_claims.py` refuses to export unless all 160 runs are present and consistent. Nothing is written to `evals/results/` until then.

A run that crashes leaves no record and is run again with the same command. If a fixture keeps failing, stop and raise it. Do not replace the fixture.

## Metrics per condition

Each metric is computed for each repeat (20 notes). Reports show both repeats and their mean. "Final notes" means the claims at the end of the run.

| Metric | Formula |
|---|---|
| Checker error rate | (FAILED + UNSUPPORTED claims) / all claims, in final notes, summed over the 20 notes |
| Verified claims per note | VERIFIED claims in final notes / 20 |
| Drops per note | claims the model dropped in a revise round / 20 |
| Duplicates removed | sum of `duplicates_removed`, for the draft and the revise rounds separately. Not counted as drops |
| Parse failures | LLM calls whose output failed validation twice (total) |
| Revise rounds used | mean per note, and the number of notes with 0, 1 and 2 rounds |
| Latency per note | mean of the summed node timings. Excludes model loading and MCP server startup |
| Tokens per note | mean input and output tokens, for plan, draft and revise separately |

A note with no claims, for example after a draft parse failure, stays in the 20 and adds 0 verified claims.

## What the loop did

For every claim rejected in the draft of a loop-on run, report its status before and after, and count the outcomes:

- **fixed**: VERIFIED at the end. This is a "loop fix".
- **dropped**: removed by the model.
- **duplicate**: removed by code because its new text matched another claim.
- **still failing**: FAILED or UNSUPPORTED at the end, including claims the model skipped or returned in invalid output.

Also report the checker error rate before and after the loop within the same loop-on runs (round 0 compared with the last round). This comparison does not depend on two separate runs producing the same draft. Report how many loop-off and loop-on drafts match, per model and repeat.

## Human review

The author fills in `human_label` in three files. The checker's verdict is not proof that a claim is right.

| File | Rows | Labels |
|---|---|---|
| `review_e4_fixed.csv` | every loop fix | OK, MISS, MISS_MINOR |
| `review_e4_flagged.csv` | every claim still FAILED or UNSUPPORTED in final notes | TP, TP_MINOR, FP |
| `review_e4_sample.csv` | 10 random VERIFIED claims per condition, both repeats pooled, seed 44 (40 rows) | OK, MISS, MISS_MINOR |

- **OK**: the cited facts support the whole final claim.
- **MISS**: the claim is wrong, for example a wrong number, team or comparison.
- **MISS_MINOR**: the claim adds something its cited facts do not state, for example a season or a ranking.
- **TP, TP_MINOR**: the checker was right to flag it, with the same split between wrong and unsupported.
- **FP**: the checker flagged a claim that its cited facts support.

Label the final claim: the revised text and facts if they are filled in, otherwise the original. Rows with the same `label_group` in a file have the same final claim and cited facts, so they get the same label.

## Definition of "match"

Small with the loop matches large without it if all three conditions hold. Conditions 1 and 2 must hold in each repeat. Condition 3 pools both repeats.

1. Its checker error rate is no higher.
2. Its verified claims per note are at most 1 lower.
3. At most 1 in 10 of its distinct loop fixes (FAILED or UNSUPPORTED to VERIFIED) is labeled by the author as still wrong or unsupported (MISS or MISS_MINOR).

For condition 3, take the `small_loopon` rows of `review_e4_fixed.csv` from both repeats and count each `label_group` once. With fewer than 10 distinct fixes, condition 3 is "too few fixes to judge".

| Condition 3 | Conditions 1 and 2 | Overall result |
|---|---|---|
| Too few fixes to judge | any | inconclusive on truth |
| Holds | both hold in both repeats | match |
| Holds | either fails in either repeat | does not match |
| Fails | any | does not match |

The report always shows the result of each condition next to the overall result, including when the overall result is "inconclusive on truth".

Error counts from the sampled VERIFIED claims are reported per condition as descriptive only. Ten claims per condition are too few for a statistical comparison. No significance tests are planned.

## Known limits

- **The repeats are not independent samples.** At temperature 0 the seed should have almost no effect. The two repeats mostly show how much results vary when the same run is repeated.
- **The 9B model has little to fix.** In the v2 runs the checker rejected 3 claims in 30 notes from the 9B model and 16 in 30 from the 4B model. The effect of the loop on the 9B model may be too small to measure.
- **The checker's error rate favors the loop,** because the loop revises until the checker passes. The labels on loop fixes are the test of that.
- **The checker has known gaps,** listed in `docs/VERIFIER_BACKLOG.md`. Some wrong claims count as verified in every condition.
- **Labels come from one person,** who can see the condition.
- **Latency is from one laptop** and depends on heat and other load.

## Commands

Run from the repo root, one at a time. The full list is the tags above, in run order.

```bash
uv run python evals/run_experiment.py --tag e4_small_loopoff_s42
uv run python evals/run_experiment.py --status
uv run python evals/export_claims.py --experiment e4
uv run python evals/make_review_e4.py
```
