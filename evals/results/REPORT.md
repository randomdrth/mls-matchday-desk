# MLS Matchday Desk: Eval Results

## E4 Model experiment (2x2)

*(Not yet run. Will be populated in step 10.)*

| Model | Loop | Error rate | Verified claims/note | Parse failures | Latency/note | Tokens/note |
|---|---|---|---|---|---|---|

## E3 Verifier mutation recall

Base pool: 384 VERIFIED claims from 40 runs (476 total claims).
Determinism check: 3 non-deterministic / 384 verified.

| Operator | N | Caught | Recall | Typed recall | Notes |
|---|---|---|---|---|---|
| NUMBER | 382 | 382 | 100.0% | 100.0% | 70 first-replacement collisions |
| NAME | 357 | 357 | 100.0% | 100.0% |  |
| CONTEXT | 225 | 111 | 49.3% | 30.7% | 50% recall because only some sub-types fire (all-time, sole+tied, home/away, partial window); TEAM_SWAP sub-type rarely caught |
| CITATION | 384 | 384 | 100.0% | 100.0% |  |
| UNSUPPORTED | 384 | 384 | 100.0% | 100.0% |  |
| TEAM_SWAP | 53 | 1 | 1.9% | 1.9% | both swapped names are fixture teams; NAME check allows both; documented limitation |
| NUMBER_SWAP | 298 | 3 | 1.0% | 0.3% | both numbers remain in cited facts; set-membership check passes; documented limitation |

## E5 Error attribution by stage

*(Not yet run.)*

## E2 Golden Q&A

*(Not yet run.)*

## E6 Retrieval check

*(Not yet run.)*
