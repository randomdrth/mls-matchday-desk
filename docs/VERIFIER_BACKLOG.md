# Verifier v3 backlog

Candidates for verifier v3. None is built. Results for v2 are in [REPORT.md](../evals/results/REPORT.md). Mutation operators are defined in [MUTATIONS.md](../evals/MUTATIONS.md).

## Evaluation rule

v3 must be evaluated on a new held-out fixture set. The current one (`evals/fixtures_heldout.json`) has been inspected: its errors are listed below and will shape v3. Choose the new set before building v3, and exclude every dev, held-out and experiment (`evals/fixtures_experiment.json`) fixture used so far. The current sets can still be used for development. The v2 numbers stay as reported.

## Candidates

Examples are quoted from the review CSVs in `evals/results/`. "Status" is the v2 verifier result.

### 1. "Away from home" skips the location check

The phrase contains both "home" and "away". The location check runs only when a claim has one or the other, so it never runs on this phrase. A claim that says "away from home" and cites a home record passes.

- Original claim: "Colorado Rapids is 9 wins, 0 draws, and 3 losses at home in the regular season this year."
- Mutated claim: "Colorado Rapids is 9 wins, 0 draws, and 3 losses away from home in the regular season this year."
- Cited fact: "Colorado Rapids is 9 wins, 0 draws, 3 losses at home in MLS regular-season play this season (22 goals scored, 9 conceded in 12 matches)."
- Status of the mutated claim: VERIFIED (should be flagged)
- Source: `review_sample.csv`, run `e1843230`, claim C6. The CSV holds the original claim, which is correct. The error is injected.
- How found: breaking down the CONTEXT mutation results by type. All 9 "at home" to "away from home" swaps passed, 7 of them on HOME_AWAY_RECORD claims, where a catch was expected. No unmutated claim with this error has been seen in the reviewed rows.

### 2. "New York time" read as a team

The NAME check matches "New York" to a team, so a time zone phrase is flagged when no New York team is in the fixture.

- Claim: "The match kicks off in New York time for the regular season fixture."
- Cited fact: "Orlando City SC host San Diego FC on September 5, 2026 at 7:30 PM ET."
- Status: FAILED, names not tied to fixture: ['New York'] (false flag)
- Source: `review_flagged_heldout.csv`, run `59f60a79`, claim C02.
- How found: review of flagged claims, first in v1 and again in v2 on both the dev and held-out sets.

### 3. Unsupported scope is caught only when it adds a number

STREAK facts state no season or window. A claim that adds one is flagged only if the added scope contains a number the cited facts lack, such as a year or "last 5". The wording "this season" passes.

- Missed claim: "The St. Louis City SC unbeaten run spans 15 games this season."
- Cited fact: "St. Louis City SC is on a 15-game unbeaten run."
- Status: VERIFIED (should be flagged)
- Source: `review_sample_heldout.csv`, run `7f264786`, claim C02.

Caught only because of the number:

- Year: "St. Louis City SC has scored in 15 consecutive matches during the 2026 season." (`review_flagged_heldout.csv`, run `7f264786`, claim C03)
- Window: "New York City FC has gone 4 matches without a win in their last 5." (`review_flagged.csv`, run `5eea029f`, claim C05)
- How found: comparing flagged claims with the random sample of passed claims.

### 4. TEAM_FORM facts lack the season year

This is a gap in the fact, not in the verifier check. TEAM_FORM covers the last 5 matches but does not give their season. A true claim that names the season is flagged because the year is not in the cited fact.

- Claim: "San Jose Earthquakes have suffered 3 losses in their last 5 games of the 2026 season."
- Cited fact: "San Jose Earthquakes has gone 1 win, 1 draw, 3 losses with 8 goals scored and 13 conceded in their last 5 matches."
- Status: FAILED, numbers not in cited facts: [2026.0] (false flag)
- Source: `review_flagged.csv`, run `fa0db540`, claim C05.
- How found: review of v2 flagged claims on the dev set. Three of the 8 false flags there have this cause.

### 5. Team and number binding

The verifier checks that each name and number is allowed. It does not check that a number belongs to the named team, player or field.

Wrong team:

- Claim: "Suárez has scored 2 goals in his last 5 appearances for D.C. United."
- Cited fact: "Luis Suárez has scored 13 goals for Inter Miami CF this season (2 in his last 5 appearances)."
- Status: VERIFIED (should be flagged)
- Source: `review_sample_heldout.csv`, run `37544620`, claim C12.

Wrong subject and window for the number:

- Claim: "Chicago Fire FC has scored 13 goals in their last 5 appearances for the season."
- Cited fact: "Hugo Cuypers has scored 13 goals for Chicago Fire FC this season (5 in his last 5 appearances)."
- Status: VERIFIED in v1, and still VERIFIED when re-checked with v2 (should be flagged)
- Source: `review_sample_v1.csv`, run `56424e2a`, claim C06. The v1 label is LLM-drafted. The author confirmed this example as a real error.
- How found: the mutation eval, then review of passed claims. v2 caught 0 of 69 TEAM_SWAP mutations and 0 of 365 NUMBER_SWAP mutations, both 0.0% recall.

A pattern scan of all 711 v2 VERIFIED claims found one binding error (Suárez credited to D.C. United) and none of the other checked shapes (player stat without player, wrong last-5 number, W-D-L order, scored/conceded swap, points). These pattern checks are a starting point for v3 binding. The scan is [evals/scan_binding.py](../evals/scan_binding.py).

The scan does not catch every binding error. Reading the claims turned up one it misses, because the loss count is stated as a verb ("lost all 4") and the scan reads only forms like "4 losses":

- Claim: "Austin FC is on a 6-match winless streak and has lost all 4 of their away games this season."
- Cited fact: "Austin FC is 0 wins, 2 draws, 2 losses away from home in MLS regular-season play this season (7 goals scored, 10 conceded in 4 matches)."
- Status: VERIFIED (should be flagged). Austin lost 2 of the 4 and drew 2.
- Source: `claims_dev_v2.jsonl`, run `23a46b3b`, claim C9. The author confirmed this example as a real error.

The same Austin FC claim recurs in 3 of the 4 logged 9B runs since Dec 16 on this fixture (`7VqGXPjeQv`): `31349309`, `23a46b3b` and `4e120b98`, as claim C9 with status VERIFIED each time. It was approved in the 9c smoke test (run `4e120b98`).

Run `264807c4` differs, and not because of the code: its git sha is different, but its prompts, fact text and input token counts match those of `23a46b3b`, so variation between model runs is the likely cause (temperature 0 and a fixed seed did not prevent it).

### 6. Revise rewords around the verifier

When a claim is flagged for an unsupported qualifier, the model can remove only the part the verifier detects. The claim then passes with a qualifier that is still unsupported. This is the revise-loop form of item 3.

- Before: "Philadelphia Union has gone 5 matches without a win in the 2026 regular season."
- Status before: FAILED, numbers not in cited facts: [2026.0]
- After: "Philadelphia Union has gone 5 matches without a win in the regular season."
- Cited fact: a winless STREAK fact, which states no season or competition.
- Status after: VERIFIED (should be flagged)
- Source: `runs/runs.jsonl` (local, not committed), run `32f1260c`, claims C03 and C11, round 1.
- How found: the 9c smoke test. Step 9d added a revise prompt rule to delete unsupported qualifiers. Its effect has not been measured. The verifier gap remains.

This inflates the measured gain from the loop: the error rate falls although the claim is still unsupported. Keep this in mind when reading the E4 results.

### 7. Comparative claims without support

The verifier does not check comparisons such as "leads". A claim can rank a player against teammates while citing only that player's own total.

- Claim: "Ousseni Bouda leads the Earthquakes with 4 goals this season, including 2 in his last 5 appearances."
- Cited fact: "Ousseni Bouda has scored 4 goals for San Jose Earthquakes this season (2 in his last 5 appearances)."
- Status: VERIFIED (should be flagged). The comparison may be true, but the cited fact does not support it.
- Source: `runs/runs.jsonl` (local, not committed), run `4e120b98`, claim C7.
- How found: the 9c smoke test.
