# Verifier v3 backlog

Candidates for verifier v3. None is built. Results for v2 and for E4 are in [REPORT.md](../evals/results/REPORT.md). Mutation operators are defined in [MUTATIONS.md](../evals/MUTATIONS.md).

## Evaluation rule

v3 must be evaluated on a new held-out fixture set. The current one (`evals/fixtures_heldout.json`) has been inspected: its errors are listed below and will shape v3. Choose the new set before building v3, and exclude every dev, held-out and experiment (`evals/fixtures_experiment.json`) fixture used so far. The current sets can still be used for development. The v2 numbers stay as reported.

## Candidates

Examples are quoted from the review CSVs in `evals/results/`. "Status" is the v2 verifier result. Items 8 to 11 come from the E4 experiment (`review_e4_*.csv`, `claims_e4.jsonl`). The E4 labels are LLM-drafted and confirmed by the author.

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

### 8. Fact-engine gaps: true claims the facts cannot support

This is a gap in the facts, not in the verifier. In E4, all 8 rows labeled as unsupported additions (MISS_MINOR or TP_MINOR) were checked against the match data, and all 8 are true (`true_in_data`). The model adds context that is correct but that no fact states. Two gaps cover most of them.

STREAK facts do not say when the whole streak falls within the current season:

- Claim: "Both teams have been in scoring runs this season, with CF Montréal hitting 4 consecutive matches and Orlando City SC recording 3."
- Cited facts: "CF Montréal has scored in 4 consecutive matches." and "Orlando City SC has scored in 3 consecutive matches."
- Status: VERIFIED (labeled MISS_MINOR; true in the match data)
- Source: `review_e4_sample.csv`, run `a9872893`, claim C02.
- The same gap gives the season-scope rows in items 3 and 6, for example Seattle and Real Salt Lake "winless in the 2026 regular season" (`review_e4_flagged.csv`, runs `7833bfb9` and `deb8ef07`, claim C02).

No fact says a player leads the team in goals:

- Claim: "Petar Musa leads FC Dallas with 10 goals this season, including 3 in his last 5 appearances. F1"
- Cited fact: "Petar Musa has scored 10 goals for FC Dallas this season (3 in his last 5 appearances)."
- Status: VERIFIED (labeled MISS_MINOR; true in the match data)
- Source: `review_e4_sample.csv`, run `5cce6e00`, claim C6. Item 7 has the same shape.

A season flag on STREAK facts and a team-leader flag on PLAYER_SCORING facts would let these claims cite support. Until then the verifier should keep flagging them.

Status (step 11a): done for new runs. STREAK facts whose games are all in the current regular season end with ", all in the 2026 regular season." (`season_scoped`, `display.season_year`). PLAYER_SCORING carries `team_lead` (sole, tied or none), and the text says "leads" or "is tied for the ... lead". E4 run records keep their old facts, so E4 results do not change.

### 9. False flags make the loop delete or rewrite correct claims

The loop treats every flag as an error. When the flag is false (item 2), the model deletes a correct claim or rewrites it. E4, 4B model with the loop, both repeats:

- 4 of the 7 drops were "New York time" claims, which are correct. Example: "The match kicks off in New York time on May 24, 2026." (FAILED, names not tied to fixture: ['New York']; dropped in runs `8f1a39ff` and `ce6fbea6`, claim C2).
- 3 of the 5 distinct loop fixes were rewrites of "New York time" claims. Example: "The match kicks off on September 26, 2026 in New York time." became "The match kicks off on September 26, 2026 at 8:30 PM ET." (`review_e4_fixed.csv`, runs `f131434a` and `91b68493`, claim C02). Both versions are correct.
- The other 2 fixes: one removed an unsupported year and is correct; one is still unsupported (item 6).

The loop's lower error rate therefore partly measures the checker's false flags, not wrong claims. A drop also removes a correct line from the note. Fixing item 2 is the cheapest way to reduce this.

### 10. Citation labels in claim text

The 9B model writes the prompt's fact labels into the claim text in 15.1% to 27.3% of its claims per E4 condition and repeat. The 4B model did not do this in E4. The verifier passes these claims, because "F2" is neither a checked number nor a name.

- Claim: "Brian White has scored 8 goals for Vancouver Whitecaps FC this season with 3 in his last 5 appearances. F2"
- Cited fact: "Brian White has scored 8 goals for Vancouver Whitecaps FC this season (3 in his last 5 appearances)."
- Status: VERIFIED (labeled OK on content)
- Source: `review_e4_sample.csv`, run `53c0eb74`, claim C7. Also run `2b7fff30`, claim C10 ("F8").
- How found: E4 sample review, then a count over `claims_e4.jsonl` with the pattern `\bF\d+\b` (in `evals/report.py`).

A check could flag any fact label left in the text. The text could also be cleaned in code before verification, but a check makes the problem visible in the run log.

Status (step 11a): code strips the labels after draft and after each applied revise fix, and the run record counts them per round in `labels_stripped`. That count keeps the problem visible without a verifier check. E4 run records are unchanged.

### 11. One-sided framing (out of scope)

A claim can be true and cited but selective. The verifier checks support, not balance, and this stays out of its scope. A reviewer must catch it.

- Claim: "Toronto FC has won 2 games against Inter Miami CF since their first meeting in 2020."
- Cited fact: "Inter Miami CF has won 9, Toronto FC has won 2, with 2 draws in 13 meetings since their first meeting in 2020, regular season only."
- Status: VERIFIED (labeled OK)
- Source: `review_e4_sample.csv`, run `50db9cd8`, claim C06.

### 12. "Leads [team]" against a tied or non-leading scorer

Step 11a added `team_lead` to PLAYER_SCORING facts ("sole", "tied" or "none" as of kickoff). The verifier does not read it. The sole-position check in CONTEXT matches league position only ("MLS leader", "leads MLS", "top of MLS"), so a claim that a player leads the team passes when the cited fact shows a tie or another leader.

- Example (constructed, not from E4): "Zavier Gozo leads Real Salt Lake with 6 goals this season." citing "Zavier Gozo is tied for the Real Salt Lake lead with 6 goals this season (4 in his last 5 appearances)." Expected: FAILED (CONTEXT). v2 result: VERIFIED.
- Proposed check: a claim that says a player leads a team ("leads [team]", "[team]'s leading scorer", "top scorer for [team]") fails CONTEXT when no cited PLAYER_SCORING fact for that player and team has `team_lead` "sole". This mirrors the league sole-position check. A "tied" fact supports "is tied for the [team] lead".
- Source: step 11a review. E4 run records predate `team_lead`, so E4 has no instance.

### 13. Descriptive words that claim more than the numbers

Words like "perfect", "bottom" and "winless this season" make a claim that goes beyond its numbers. The checker matches the numbers and names, not what these words mean, so the claims pass.

- Claim: "Minnesota United FC has a perfect home record of 2 wins, 1 draw, and 0 losses this season."
- Cited fact: "Minnesota United FC is 2 wins, 1 draw, 0 losses at home in MLS regular-season play this season (3 goals scored, 0 conceded in 3 matches)."
- Status: VERIFIED (labeled MISS). A draw makes the record unbeaten, not perfect.
- Source: `review_demo.csv`, run `87b1e473`, claim C11.

- Claim: "CF Montréal sits at the bottom of the table, ranked 27th with only 9 points."
- Cited fact: "CF Montréal is 27th in MLS with 9 points (14 goals scored, 23 conceded) through 10 regular-season matches."
- Status: VERIFIED (labeled MISS_MINOR). 27th of 30 is near the bottom.
- Source: `review_demo.csv`, run `f7a395bc`, claim C03.

- Claim: "Both teams are currently winless in the 2026 regular season."
- Cited facts: "Toronto FC has gone 6 matches without a win, all in the 2026 regular season." and "Charlotte FC has gone 5 matches without a win, all in the 2026 regular season."
- Status: VERIFIED (labeled MISS). Both are on winless runs, not winless all season.
- Source: `review_demo.csv`, run `e05a2959`, claim C02.
- How found: a targeted check of demo-run claims that looked likely to be wrong. This is not a random sample, so it gives no miss rate.

Candidate fix: map each such word to the fact values it needs, and fail CONTEXT when no cited fact has them. For example, "bottom" needs `pts_rank == n_teams`, "perfect" needs `draws == 0` and `losses == 0`, and "winless this season" needs season `wins == 0`. Start with a short word list and extend it from review.

### 14. Numbers written as words (low priority)

The 4B model sometimes writes numbers as words ("twelve points"). The checker reads spelled numbers one to twenty, so these are checked. Once it garbled a number: "five.1" for 5.1. The checker read only the "1" and flagged it, which was correct.

- Claim: "Philadelphia Union has scored six goals from an expected 11.1 xG, finishing five.1 below expectation."
- Status: FAILED, numbers not in cited facts: [1.0]
- Source: `claims_demo.jsonl`, run `124f3778`, claim C10. Also C09 ("twelve points").
- Candidate fix: a drafting-prompt rule to write numbers as digits. This is a prompt change, not a verifier change.
