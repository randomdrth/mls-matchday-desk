# MLS Matchday Desk: Eval Results

## E4 Model experiment (2x2)

Does a verify-revise loop let the 4B model (`qwen3.5:4b`) match the 9B model (`qwen3.5:9b`)? Design, metrics and the decision table were committed before any run: [EXPERIMENT.md](../EXPERIMENT.md). 20 fixtures, 4 conditions, 2 repeats (seeds 42 and 43), 160 runs, temperature 0, no human review. Source: `claims_e4.jsonl` and `review_e4_*.csv`.

### Verdict: small with the loop vs large without it

| Condition | s42 | s43 | Result |
|---|---|---|---|
| 1. Checker error rate no higher | 0.0% vs 0.0%: holds | 0.0% vs 0.0%: holds | holds |
| 2. Verified claims/note at most 1 lower | 13.20 vs 11.50: holds | 13.05 vs 11.25: holds | holds |
| 3. At most 1 in 10 distinct loop fixes labeled MISS or MISS_MINOR | pooled | pooled | 1 of 5 distinct fixes: too few fixes to judge |

**Pre-registered result: inconclusive on truth.**

With the loop, the 4B model matched the 9B model on the checker's error rate and verified claims per note in both repeats, using 24.8% more tokens per note (2345 vs 1879). Only 5 distinct loop fixes exist, fewer than the 10 needed to judge condition 3, so the experiment cannot say whether the loop's changes made the notes more true.

### Per-condition results

Means are over the two repeats. Latency is the mean of summed node timings per note. Tokens are means per note; revise tokens average over all 20 notes.

| Condition | Repeat | Checker error rate | Verified claims/note | Drops/note | Duplicates removed (draft / revise) | Parse failures | Revise rounds (notes with 0/1/2) | Latency/note (s) | Plan tokens in/out | Draft tokens in/out | Revise tokens in/out | Total tokens/note |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| small_loopoff | s42 | 2.6% (7/266) | 12.95 | 0.00 | 0 / 0 | 0 | 0.00 (20/0/0) | 31.6 | 217 / 136 | 747 / 871 | 0 / 0 | 1971 |
| small_loopoff | s43 | 3.0% (8/265) | 12.85 | 0.00 | 0 / 0 | 0 | 0.00 (20/0/0) | 44.7 | 217 / 136 | 747 / 872 | 0 / 0 | 1972 |
| **small_loopoff** | mean | 2.8% | 12.90 | 0.00 | 0.0 / 0.0 | 0.0 | 0.00 | 38.1 | 217 / 136 | 747 / 872 | 0 / 0 | 1971 |
| small_loopon | s42 | 0.0% (0/264) | 13.20 | 0.15 | 0 / 0 | 0 | 0.40 (13/6/1) | 39.1 | 217 / 138 | 747 / 879 | 341 / 30 | 2352 |
| small_loopon | s43 | 0.0% (0/261) | 13.05 | 0.20 | 0 / 0 | 0 | 0.40 (12/8/0) | 49.0 | 217 / 136 | 747 / 872 | 340 / 26 | 2338 |
| **small_loopon** | mean | 0.0% | 13.12 | 0.17 | 0.0 / 0.0 | 0.0 | 0.40 | 44.1 | 217 / 137 | 747 / 876 | 340 / 28 | 2345 |
| large_loopoff | s42 | 0.0% (0/230) | 11.50 | 0.00 | 0 / 0 | 0 | 0.00 (20/0/0) | 39.3 | 217 / 112 | 754 / 816 | 0 / 0 | 1899 |
| large_loopoff | s43 | 0.0% (0/225) | 11.25 | 0.00 | 0 / 0 | 0 | 0.00 (20/0/0) | 39.8 | 217 / 112 | 754 / 776 | 0 / 0 | 1859 |
| **large_loopoff** | mean | 0.0% | 11.38 | 0.00 | 0.0 / 0.0 | 0.0 | 0.00 | 39.5 | 217 / 112 | 754 / 796 | 0 / 0 | 1879 |
| large_loopon | s42 | 0.4% (1/227) | 11.30 | 0.00 | 10 / 0 | 0 | 0.05 (19/1/0) | 40.8 | 217 / 112 | 754 / 863 | 46 / 4 | 1995 |
| large_loopon | s43 | 0.0% (0/232) | 11.60 | 0.00 | 0 / 0 | 0 | 0.00 (20/0/0) | 39.3 | 217 / 112 | 754 / 810 | 0 / 0 | 1893 |
| **large_loopon** | mean | 0.2% | 11.45 | 0.00 | 5.0 / 0.0 | 0.0 | 0.03 | 40.0 | 217 / 112 | 754 / 837 | 23 / 2 | 1944 |

- Latency comes from one laptop and varies with heat. All s43 runs came after all s42 runs, in reverse condition order (s42: small first; s43: large first). From s42 to s43, small_loopoff +13.1 s, small_loopon +9.8 s, large_loopoff +0.5 s, large_loopon -1.5 s. Latency differences between conditions are not a reliable model comparison.
- The 9B model wrote citation labels such as "F2" into the claim text in 15.1% to 27.3% of its claims per condition and repeat. The 4B model did so in at most 0.0% of its claims. The checker passes these claims (backlog item 10).

### What the loop did

Outcome of every claim the checker rejected in a loop-on draft. A fix is a claim that is VERIFIED at the end. Error rates compare round 0 with the last round of the same runs.

| Condition | Repeat | Rejected in draft | Fixed | Dropped | Duplicate | Still failing | Error rate, round 0 | Error rate, last round |
|---|---|---|---|---|---|---|---|---|
| small_loopon | s42 | 8 | 5 | 3 | 0 | 0 | 3.0% (8/267) | 0.0% (0/264) |
| small_loopon | s43 | 8 | 4 | 4 | 0 | 0 | 3.0% (8/265) | 0.0% (0/261) |
| large_loopon | s42 | 1 | 0 | 0 | 0 | 1 | 0.4% (1/227) | 0.4% (1/227) |
| large_loopon | s43 | 0 | 0 | 0 | 0 | 0 | 0.0% (0/232) | 0.0% (0/232) |

- **Fixes:** 9 fix rows, 5 distinct (rows with the same `label_group` are one fix). 4 are labeled OK. 3 of those are rewrites of "New York time" false flags: the original claim was correct, and so is the rewrite. 1 is labeled MISS_MINOR: the model removed the year the checker detects but kept a season scope the facts do not state (backlog item 6).
- **Drops:** 7. Each dropped claim also appears, word for word, as a flagged claim in a loop-off run, so it carries that label: 4 FP, 2 TP, 1 TP_MINOR. The loop deleted 4 correct claims because of checker false flags.

| Condition | Repeat | Claim | Checker reason | Label |
|---|---|---|---|---|
| small_loopon | s42 | The match kicks off in New York time for the Toronto FC home game. | names not tied to fixture: ['New York'] | FP |
| small_loopon | s42 | Toronto FC has gone 6 matches without a win in their last 5. | numbers not in cited facts: [6.0] | TP |
| small_loopon | s42 | The match kicks off in New York time on May 24, 2026. | names not tied to fixture: ['New York'] | FP |
| small_loopon | s43 | The match kicks off in New York time for the Toronto FC home game. | names not tied to fixture: ['New York'] | FP |
| small_loopon | s43 | Since their first meeting in 2015, the all-time record shows CF Montréal and Orlando City SC tied at 10 wins each with seven draws. | all-time is forbidden; data starts 2013 | TP_MINOR |
| small_loopon | s43 | Toronto FC has gone 6 matches without a win in their last 5. | numbers not in cited facts: [6.0] | TP |
| small_loopon | s43 | The match kicks off in New York time on May 24, 2026. | names not tied to fixture: ['New York'] | FP |

Drafts that match between loop off and loop on (same model, seed and fixture; round 0 draft rebuilt from the revision log):

| Model | s42 | s43 |
|---|---|---|
| small | 8 of 20 | 18 of 20 |
| large | 6 of 20 | 12 of 20 |

### Labels

Labels were drafted by an LLM and confirmed by the author, who could see the condition. Rows with the same `label_group` share one final claim and are counted once where marked "distinct".

| File | Condition | Rows | Labels (rows) |
|---|---|---|---|
| review_e4_flagged.csv | small_loopoff | 15 | FP 10, TP 2, TP_MINOR 3 |
| review_e4_flagged.csv | small_loopon | 0 | none |
| review_e4_flagged.csv | large_loopoff | 0 | none |
| review_e4_flagged.csv | large_loopon | 1 | TP 1 |
| review_e4_sample.csv | small_loopoff | 10 | MISS_MINOR 1, OK 9 |
| review_e4_sample.csv | small_loopon | 10 | OK 10 |
| review_e4_sample.csv | large_loopoff | 10 | MISS_MINOR 1, OK 9 |
| review_e4_sample.csv | large_loopon | 10 | MISS_MINOR 1, OK 9 |

- **Unsupported additions** (MISS_MINOR, TP_MINOR): 8 rows in the three files. 8 of 8 are true in the match data (`true_in_data`): the claims add something the cited facts do not state, such as a season scope or "leads the team", but the addition is correct.
- **Real errors** (MISS, TP): 2 distinct.
  - small_loopoff: "Toronto FC has gone 6 matches without a win in their last 5." ("6 matches without a win in their last 5" contradicts itself; the cited fact is a last-5 record)
  - large_loopon: "Houston Dynamo FC has gone 0 wins in their last 5 matches with 16 goals scored and 20 conceded." (team record built from player facts: 16 is Guilherme's goal total, and 0 wins and 20 conceded are not in the facts)
- The sample covers 10 VERIFIED claims per condition. It is too small to compare conditions and is descriptive only.

## Verifier review

Every flagged claim was labeled, plus a random sample of claims that passed.

- False flag: the claim is fine and should have passed.
- Real error: the claim contradicts its cited facts.
- Unsupported addition: the claim adds scope its cited facts do not state, such as "in the 2026 season" on a streak.
- Sampled miss: a claim in the passed sample that should have been flagged.

Labels: v2 uses `human_label`. An LLM drafted those labels and the author confirmed them. v1 uses `claude_label`. v1 labels are LLM-drafted and not confirmed, except four rows the author confirmed: the Cuypers example and the 3 flags added later (see below).

### v1 vs v2, dev set

| Verifier | Labels | Total claims | Flags | False flags | Real errors | Unsupported additions | Sampled misses |
|---|---|---|---|---|---|---|---|
| v1 | claude_label (not confirmed, except four rows) | 476 | 95 | 87 | 1 | 7 | 3 of 30 (2 wrong, 1 unsupported, 1 unresolved) |
| v2 | human_label (confirmed) | 486 | 16 | 8 | 2 | 6 | 2 of 30 (0 wrong, 2 unsupported) |

v1 and v2 were scored on separate drafts of the same 20 fixtures, so the claims differ. v2 was built after reviewing v1 flags on this set. The held-out set is the fairer test.

v1 was originally counted by claim id and showed 92 flags. Some drafts repeat a claim id, which hid 3 flagged claims. Counted by position, v1 has 95 flags. The author labeled the added 3: 2 false flags and 1 unsupported addition. The v2 counts are not affected.

1 of the 2 v2 real errors was flagged for an unrelated reason: the word "first" in "first half" was read as the number 1.

### v2, held-out set

| Verifier | Labels | Total claims | Flags | False flags | Real errors | Unsupported additions | Sampled misses |
|---|---|---|---|---|---|---|---|
| v2 | human_label (confirmed) | 244 | 3 | 1 | 0 | 2 | 5 of 20 (1 wrong, 4 unsupported) |

### Sample sizes

| Set | Fixtures | Runs | Total claims | Flags labeled | Passed claims sampled |
|---|---|---|---|---|---|
| v1 dev | 20 | 40 | 476 | 95 | 30 of 381 |
| v2 dev | 20 | 40 | 486 | 16 | 30 of 470 |
| v2 held-out | 10 | 20 | 244 | 3 | 20 of 241 |

The held-out samples are small: 3 flags and 20 passed claims. One label changes the picture, so read these as counts, not rates.

## E3 Verifier mutation recall (v2, dev set)

Base pool: 470 VERIFIED claims from 40 runs (486 total claims).

Determinism: 0 of 470 verified claims changed status when re-verified unchanged.

Collisions: for 81 of 468 NUMBER mutations, the first replacement tried was already in the cited facts, so a later one was used.

| Operator | N | Caught | Recall | Typed recall | Notes |
|---|---|---|---|---|---|
| NUMBER | 468 | 468 | 100.0% | 100.0% | 81 collisions |
| NAME | 438 | 438 | 100.0% | 100.0% |  |
| CONTEXT | 287 | 138 | 48.1% | 26.1% | window swaps are only partly expected to be caught (see MUTATIONS.md); every "at home" to "away from home" swap was missed, though a catch is expected on HOME_AWAY_RECORD claims |
| CITATION | 470 | 470 | 100.0% | 100.0% |  |
| UNSUPPORTED | 470 | 470 | 100.0% | 100.0% |  |
| TEAM_SWAP | 69 | 0 | 0.0% | 0.0% | both names are fixture teams, so the NAME check passes |
| NUMBER_SWAP | 365 | 0 | 0.0% | 0.0% | both numbers are in the cited facts, so the NUMBER check passes |

## Known blind spots (v2)

All examples are from the held-out review CSVs. Candidate fixes for v3 are in the [verifier backlog](../../docs/VERIFIER_BACKLOG.md).

### Team and number binding

The verifier checks that each name and number is allowed. It does not check that they belong together. This example credits Suárez's goals to D.C. United, the other team in the fixture.

- Claim: "Suárez has scored 2 goals in his last 5 appearances for D.C. United."
- Cited fact: "Luis Suárez has scored 13 goals for Inter Miami CF this season (2 in his last 5 appearances)."
- Verifier: VERIFIED

The mutation eval shows the same gap: TEAM_SWAP caught 0 of 69, NUMBER_SWAP caught 0 of 365.

### Unsupported scope

Scope added to a streak is caught only when it brings in a number the cited facts lack, usually a year and sometimes a window such as "last 5". "This season" passes. Both claims below are from the same note.

Missed, no year:

- Claim: "The St. Louis City SC unbeaten run spans 15 games this season."
- Cited fact: "St. Louis City SC is on a 15-game unbeaten run."
- Verifier: VERIFIED

Caught, because of the year:

- Claim: "St. Louis City SC has scored in 15 consecutive matches during the 2026 season."
- Cited fact: "St. Louis City SC has scored in 15 consecutive matches."
- Verifier: FAILED (numbers not in cited facts: [2026.0])

### "New York time" read as a team

The NAME check matches "New York" to a team. This is a false flag.

- Claim: "The match kicks off in New York time for the regular season fixture."
- Cited fact: "Orlando City SC host San Diego FC on September 5, 2026 at 7:30 PM ET."
- Verifier: FAILED (names not tied to fixture: ['New York'])

## Known issues

- `parse_failures` is unreliable in run records written before the verify-revise loop was added (records without a `max_revise_rounds` field). It is always 0 there. The counter was updated on a copy of the agent state, so failures were never logged. Do not compare it with later runs.
- `token_counts` is too low in run records written before commit 833cc4e, for any run where a call was retried after a parse error. Only the second call was recorded. Those records do not show which runs had a retry.

## E5 Error attribution by stage

*(Not yet run.)*

## E2 Golden Q&A

*(Not yet run.)*

## E6 Retrieval check

*(Not yet run.)*
