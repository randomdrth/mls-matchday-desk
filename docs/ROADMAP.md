# Roadmap

Direction, not a commitment. Items move into SPEC.md only when they are scheduled, and into the README only when they are built and measured.

## North star
A matchday desk that runs live every MLS matchday, in English and Spanish, on a laptop, where the model can't get a number wrong by construction, and every claim is checked, measured and published.

## Phase 1: finish the core (current)
SPEC.md steps 7 to 13: mutation eval, pgvector, revise loop and human review, the 4B vs 9B experiment, review page, README with results, and a static demo site.

## Phase 2: signature features
1. **Number-safe generation.** The model writes slot references instead of numbers ("San Jose has {F3.wins} wins in its last {F3.n}"), and code fills the values from the facts. Wrong and swapped numbers become impossible by construction. Compare with free-text mode on the same fixtures: error rate, fluency, verified claims per note.
2. **Live matchday mode.** Generate notes for every upcoming fixture before each matchday and publish them to the static site automatically. Track accuracy across a season.
3. **Verified Spanish notes.** Notes in Spanish from the same facts. Numbers, names and citations are language-independent; context qualifiers need a Spanish lexicon.
   Prerequisites (SPEC 18 rule 3, not yet done):
   - Fact text templates: move from inline f-strings in each generator to a per-language table keyed by FactType (English first).
   - Qualifier lexicons: the verifier's location, window, outcome and direction keyword lists need to live in a language table, not scattered through verifier.py.
   - Spelled-number table: extract.py's one-to-twenty mapping needs a per-language structure so a Spanish verifier can recognize "uno", "dos", etc.

## Phase 3: depth
- **A second league.** The data source also covers NWSL. Should need config and a cache run, not code changes.
- **Salience learned from editor feedback.** Use saved approve, edit, drop and reject actions to learn which fact types editors keep, and compare with the hand-set formulas. Exclude rows in `runs/feedback.jsonl` with reviewer `smoke_test`: they come from testing the tool, not from editorial judgment.
- **Claim-to-fact binding in the verifier.** Check that each number belongs to the right field and subject, not only that it appears in the cited facts. This and the other verifier v3 candidates, with examples, are in [VERIFIER_BACKLOG.md](VERIFIER_BACKLOG.md).

## Phase 4: write it up
A technical write-up: can small local models write trustworthy sports notes? Results, blind spots, and what fixed them.

## Parked
- Video or highlight tagging (rights for public match footage are unclear).
- Hosted live inference (cost; the static site covers the demo).
