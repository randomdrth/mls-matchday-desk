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

Transformation: take the first such number N. Compute R = round(N + 1000, 2).
Check whether R is already in the set of supported numbers from the cited facts.
If yes, that is a collision; set R = round(N * 7 + 100, 2) instead. Replace
the first text token that produced N with the string representation of R.

One mutation per claim. At most one claim per original claim_id.

Expected error type: NUMBER.

Metric extra: `n_collisions` = count of claims where the first replacement
(N + 1000) was already in the cited-fact supported-number set.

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
   Triggers verifier rule: "all-time is forbidden; data starts 2013".
   Expected to be caught: YES.

2. "last 5" -> "this season"
   Swaps a window qualifier.
   Expected to be caught: NO (verifier does not check window conflicts).

3. "this season" -> "last 5"
   Swaps a window qualifier.
   Expected to be caught: NO.

4. "home" -> "away" or "away" -> "home" (whole word)
   Swaps a location qualifier.
   Expected to be caught: NO (verifier does not check location conflicts).

One mutation per claim.

Expected error type: CONTEXT (only for sub-type 1; recall for 2–4 is 0%).
Limitation: sub-types 2–4 are included to measure the coverage gap; the 0%
recall for those sub-types is an honest finding, not a failure of the eval.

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

Expected error type: NAME (the team names after swapping are fixture teams but
no longer match the subjects of the cited facts, which are team-specific).

Note: if only one team appears in the claim, the mutation is skipped (no
meaningful swap).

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

## False-flag rate

The same VERIFIED base claims are re-run through the verifier verbatim (no
mutations). If any are no longer VERIFIED, that is a false flag and indicates
non-determinism. Expected: 0%.

## Review outputs

`evals/results/review_flagged.csv`: every FAILED or UNSUPPORTED claim from the
40 base runs. Columns: run_id, model, fixture_id, claim_id, claim_text,
cited_fact_texts, verifier_status, reasons, human_label.

`evals/results/review_sample.csv`: 30 VERIFIED claims sampled at random with
seed 42. Same columns. Intended for human precision labeling.
