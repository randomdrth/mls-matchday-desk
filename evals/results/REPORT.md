# MLS Matchday Desk: Eval Results

## E4 Model experiment (2x2)

*(Not yet run. Will be populated in step 10.)*

| Model | Loop | Error rate | Verified claims/note | Parse failures | Latency/note | Tokens/note |
|---|---|---|---|---|---|---|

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
