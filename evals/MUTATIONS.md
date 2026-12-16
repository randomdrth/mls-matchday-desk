# Mutation Operator Definitions (E3)

Fixed 2026-12-16 before any results exist. Seed: 42.
Minimum target: 50 mutations per operator where the pool allows; actual counts
are reported after runs.

## Base claim pool

Source: 40 notes runs (20 eval fixtures from `evals/fixtures.json` x {small,
large} model, loop=off, `experiment=mutation_base`). The pool consists of every
claim whose verifier status is VERIFIED.

## Operators

### Easy operators

#### NUMBER

Applies when: the claim contains at least one number (digit, decimal, percent,
ordinal, or spelled one–twenty) that matches a value or display entry in its
cited facts (after rounding to 0–2 decimal places, as the verifier does).

Transformation: take the first such number N in the claim that is in the cited
facts. Try replacements in order until one is not in the cited facts:
  integer N: try N+1, N-1, N+2, N-2, ...
  decimal N (1 or 2 dp): try N+0.1, N-0.1, N+0.2, N-0.2, ...
"Not in the cited facts" means the candidate value is not in the supported-number
set after the same rounding check the verifier uses.

Replace the first text token that produced N with the string representation of
the chosen replacement, preserving decimal places.

One mutation per claim.

Expected error type: NUMBER.

Metric extra: `n_collisions` = count of claims where N+1 (or N+0.1 for
decimals) was already in the cited-fact supported-number set (i.e., the first
candidate collided and the second was used instead).

#### NAME

Applies when: the claim text contains at least one name from the verifier
lexicon (team full name, short name, abbreviation, or player name) that is a
subject of a cited fact for this claim.

Transformation: replace the first such name with a randomly selected entity of
the same kind (team for a team name, player for a player name) drawn from the
full data cache. The replacement must not be a fixture team and must not be a
subject of any cited fact in this claim. Names are selected without replacement
across the pool for a given fixture (seed-controlled).

One mutation per claim.

Expected error type: NAME.

#### CONTEXT

Applies when: the claim text contains at least one of the target strings listed
below (whole-word, case-insensitive match).

Transformations in priority order (first match wins):

1. "since 2013" -> "all-time"
   Triggers the absolute rule: "all-time is forbidden; data starts 2013".
   Expected to be caught: YES.

2. "tied for Nth" -> "leads MLS" (or similar sole-position phrase)
   Applies when cited fact display contains "tied". Triggers the
   sole-position conflict check.
   Expected to be caught: YES.

3. "last 5" -> "this season" (and vice versa: "this season" -> "last 5")
   Swaps a window qualifier.
   "last 5" -> "this season": caught when ALL cited facts have only "last N"
   qualifier (e.g. TEAM_FORM); NOT caught when cited fact also has a season
   qualifier (e.g. PLAYER_SCORING embeds last-5 data under "2026 season").
   "this season" -> "last 5": caught when ALL cited facts have only a season
   qualifier (e.g. SEASON_RANK, XG_DELTA).
   Expected to be caught: partially (see note in verifier — "last N" claims
   against season-qualified facts are intentionally not flagged).

4. "home" -> "away" or "away" -> "home" (whole word)
   Swaps a location qualifier. Caught when cited fact's ONLY location qualifier
   is the opposite (e.g. claim says "home" but cites the away HOME_AWAY_RECORD).
   Expected to be caught: YES for HOME_AWAY_RECORD-based claims.

One mutation per claim (first matching sub-type wins).

Expected error type: CONTEXT.

#### CITATION

Applies when: the claim has at least one fact_id (all VERIFIED claims do).

Transformation: replace the first fact_id with the string
"fake-fact-id-{uuid4}". The uuid4 is generated from the seeded RNG.

One mutation per claim.

Expected error type: CITATION.

#### UNSUPPORTED

Applies to: all VERIFIED claims.

Transformation: set fact_ids to [].

One mutation per claim.

Expected error type: UNSUPPORTED (via "no fact citations" rule).

### Hard operators

#### TEAM_SWAP

Applies when: the claim text contains at least one name form of the home team
AND at least one name form of the away team (whole-word matches from the
verifier lexicon).

Transformation: collect all name forms for the home team and all name forms for
the away team from the lexicon. Replace every occurrence of a home team name
with the corresponding away team name, and every occurrence of an away team name
with the corresponding home team name. Longer names are replaced before shorter
ones to avoid partial overlaps.

Expected error type: NAME.

Likely NOT caught by the current verifier. The NAME check allows any name that
is a fixture team (regardless of which team is cited). After swapping, both
team names are still fixture teams, so both pass the NAME check. This is a
documented limitation of the NAME check: it confirms teams are in the fixture
but does not confirm they match the cited fact's subjects.

Expected recall: approximately 0%.

#### NUMBER_SWAP

Applies when: the claim text contains at least two distinct numbers, both of
which appear in the supported-number set of the cited facts.

Transformation: find the first two such numbers N1 and N2 (in left-to-right
order in the text, N1 != N2). Replace the text token for N1 with the string
representation of N2 and the token for N2 with the string representation of N1.

Expected error type: NUMBER.

Important known limitation: after swapping, both N1 and N2 remain present in
the claim, and both are still in the supported-number set from the cited facts.
The verifier's NUMBER check asks "is each claim number in the cited facts?" — a
set membership check. Both swapped numbers still pass this check. Therefore the
expected recall for NUMBER_SWAP is approximately 0%. This is a confirmed
limitation of set-based number verification and is reported honestly.

## Metrics per operator

- `n_applied`: total mutations generated
- `caught`: mutations where re-verified status != VERIFIED
- `caught_typed`: caught where the expected error type is in the error_types list
- `recall`: caught / n_applied
- `typed_recall`: caught_typed / n_applied
- `n_collisions` (NUMBER only): see above

## Known limitations (CONTEXT outcome group)

The CONTEXT outcome check (unbeaten vs winless) uses support-based logic: it
flags only when no cited fact supports the claimed outcome type.  It does NOT
scope the check to cited facts about the same subject as the outcome term.

Example that passes (correctly): "Alpha FC is on a 4-game unbeaten run despite
their winless streak." — both facts are about Alpha FC; "unbeaten run" fact
provides support, so no flag.

Example that passes (over-permissively): "Alpha FC is on a 4-game unbeaten run
while Beta United has gone 4 matches without a win." — the unbeaten fact is
about Alpha FC and the winless fact is about Beta United; both are cited. The
check sees an "unbeaten run" qualifier and allows the "unbeaten" term to pass,
even though a claim asserting Beta United is unbeaten while only an Alpha FC
unbeaten fact is cited would be wrong. This is an acknowledged limitation.

The xfail regression test in `tests/test_verifier_v2.py`
(`test_context_outcome_xfail_cross_subject`) documents this exact case.

## Determinism check

The same VERIFIED base claims are re-verified verbatim (no mutations) at eval
time. If any re-verify as FAILED or UNSUPPORTED, that indicates non-determinism
in the verifier. Expected: 0 non-determistic claims.

The report also prints how many runs used the `_rebuild_facts` fallback (run
records that predate the `retrieved_facts` field). The expected count is 0 for
runs recorded with verifier v2 or later.

This is not a precision measurement. Precision (how many VERIFIED claims are
genuinely correct) is measured by human labeling of evals/results/review_sample.csv.

## Review outputs

`evals/results/review_flagged.csv`: every FAILED or UNSUPPORTED claim from the
40 base runs. Columns: run_id, model, fixture_id, claim_id, claim_text,
cited_fact_texts, verifier_status, reasons, human_label.

`evals/results/review_sample.csv`: 30 VERIFIED claims sampled at random with
seed 42. Same columns. Intended for human precision labeling.
