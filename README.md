# MLS Matchday Desk

A verified AI drafting tool for MLS pregame notes, aimed at the trust problem in AI sports content: every claim must trace to a code-computed stat, or it gets flagged for review. The pipeline drafts, cites and checks each claim in code. An optional loop sends rejected claims back to the model to fix or drop. By default, a run then stops for a person to approve, edit, drop or reject.

Live demo: https://randomdrth.github.io/mls-matchday-desk/. It shows the drafted notes for each match with the checker's verdict on every claim, plus the verifier and model experiment results.

![MLS Matchday Desk architecture](docs/architecture.svg)

## Assumed user and workflow

Assumed user: league and club communications staff who write pregame notes before each match. They compile stats and storylines for both teams; broadcasters, reporters, and social teams consume the notes. Errors matter because notes get read on air and reprinted. This workflow is inferred from common practice in US pro sports, not from inside knowledge of MLS.

The agent surfaces the most interesting stats and storylines for a given fixture. Each factual claim cites the specific code-computed fact that supports it, so a staff member can review and approve instead of compiling from scratch.

## Status

**Built**
- Validated local Parquet cache from American Soccer Analysis: MLS results since 2013 (for head-to-head) and per-game team and player stats for 2025-26
- As-of leakage protection: every fact uses only games strictly before kickoff, enforced in code with tests
- 8 deterministic fact types: TEAM_FORM, STREAK, HOME_AWAY_RECORD, HEAD_TO_HEAD, SEASON_RANK, XG_DELTA, PLAYER_SCORING, LAST_MEETING
- 8-tool MCP server working in Claude Desktop; typed input/output schemas, entity resolution, stable fact IDs
- LangGraph agent drafting cited notes with local Qwen 3.5 4B and 9B via Ollama
- JSONL run log with per-node timings, token counts, git sha, and dirty flag
- Code-only claim verifier (CITATION, NUMBER, NAME, CONTEXT, UNSUPPORTED error types)
- Verify-revise loop (max 2 rounds, off by default)
- Model experiment (E4): 4B vs 9B, loop off vs on, 160 runs on 20 fixtures not used in development, with labeled loop fixes, flags and a sample of passed claims
- Verifier evals: injected-error recall, and labeled review of real drafts on a dev set and a held-out set
- Human review from the command line: approve, reject, edit or drop claims. A draft waits in a SQLite checkpoint until reviewed, and every action is logged

**In progress**
- FastAPI endpoints and a review page
- Remaining evals: golden Q&A, error attribution, retrieval check
- pgvector retriever (currently using in-memory salience index)

## Results

Full tables, definitions and examples: [evals/results/REPORT.md](evals/results/REPORT.md).

### Model experiment (E4)

Question: does the verify-revise loop let the 4B model match the 9B model? The design and decision rule were committed before any run ([evals/EXPERIMENT.md](evals/EXPERIMENT.md)).

| Condition (mean of 2 repeats) | Checker error rate | Verified claims/note | Total tokens/note |
|---|---|---|---|
| 4B, loop off | 2.8% | 12.90 | 1971 |
| 4B, loop on | 0.0% | 13.12 | 2345 |
| 9B, loop off | 0.0% | 11.38 | 1879 |
| 9B, loop on | 0.2% | 11.45 | 1944 |

- With the loop, the 4B model matched the 9B model on the checker's error rate (0.0% in both repeats) and on verified claims per note, using 24.8% more tokens per note.
- The loop made only 5 distinct fixes, fewer than the 10 needed to judge whether its changes are true. The pre-registered result is **inconclusive on truth**.
- Most loop changes were rewrites or deletions of checker false flags. 3 of the 5 fixes rewrote correct "New York time" claims, and 4 of the 7 drops deleted them. 1 fix is still unsupported.
- All 8 claims labeled as unsupported additions are true in the match data; the facts just do not state them. There were 2 distinct real errors among the labeled claims.
- The checker's error rate favors the loop, because the loop revises until the checker passes. Labels are LLM-drafted and confirmed by the author. Latency varies with laptop heat and is not compared here.

### Verifier

| Verifier v2 | Total claims | Flags | False flags | Real errors | Unsupported additions | Sampled misses |
|---|---|---|---|---|---|---|
| Dev set | 486 | 16 | 8 | 2 | 6 | 2 of 30 |
| Held-out set | 244 | 3 | 1 | 0 | 2 | 5 of 20 |

- v1 raised 95 flags on 476 dev claims: 87 false flags, 1 real error and 7 unsupported additions. v1 labels are LLM-drafted and not confirmed, except four rows the author confirmed. v2 labels are LLM-drafted and confirmed by the author.
- Injected errors: v2 caught 100.0% of wrong numbers, wrong names, fake citations and missing citations, and 48.1% of context changes.
- It caught 0 of 69 team swaps and 0 of 365 number swaps. It checks that names and numbers are allowed, not that they belong together.
- Of the 5 held-out misses, 1 was wrong and 4 added scope the facts do not state, such as "this season" on a streak.
- The held-out samples are small: 3 flags and 20 passed claims.

## Sample output

Excerpt, copied verbatim from runs/e3a26e62-9bdf-4311-974e-b35be571b737.md (9B, drafted before the verifier was added):

```
## Headline
- San Jose Earthquakes enters as MLS leaders with 21 points after 8 matches, while Austin FC sits tied for 23th with just 7 points. *[7VqGXPjeQv:SEASON_RANK:0KPqjA456v:f4ae9299, 7VqGXPjeQv:SEASON_RANK:gpMOLwl5zy:5edb5f4f]*
- The Earthquakes are on a 4-game winning streak, whereas Austin FC has gone 6 matches without a win. *[7VqGXPjeQv:STREAK:0KPqjA456v:winning:d5dd86b4, 7VqGXPjeQv:STREAK:gpMOLwl5zy:winless:b7f6bd86]*

## Form
- San Jose has won 4 of their last 5 matches, scoring 11 goals and conceding only 3 in that span. *[7VqGXPjeQv:TEAM_FORM:0KPqjA456v:031ba7b9]*
- Austin FC has drawn 3 times and lost 2 of their last 5 matches, tallying 7 goals scored against 9 conceded. *[7VqGXPjeQv:TEAM_FORM:gpMOLwl5zy:14fbcd79]*
- Austin FC is winless in their last 4 away matches this season, having scored 7 and conceded 10 on the road. *[7VqGXPjeQv:HOME_AWAY_RECORD:gpMOLwl5zy:ffcb95ae]*

## Head to Head
- San Jose leads the all-time regular-season series with 3 wins compared to Austin FC's 2 wins in 11 meetings since 2021. *[7VqGXPjeQv:HEAD_TO_HEAD:0KPqjA456v:gpMOLwl5zy:e226d0ec]*
- The teams last met on October 18, 2025, when San Jose defeated Austin FC 2-1 at home. *[7VqGXPjeQv:LAST_MEETING:0KPqjA456v:gpMOLwl5zy:a3ec7181]*

## Players
- Ousseni Bouda leads San Jose with 4 goals this season, including 2 strikes in his last 5 appearances. *[7VqGXPjeQv:PLAYER_SCORING:ljqELmeo5x:574c87c9]*
- Preston Judd has contributed 3 goals for San Jose this season, with 1 goal in his last 5 matches. *[7VqGXPjeQv:PLAYER_SCORING:4JMAkkK1qK:9bd01c64]*
```

This run shows three issues a reviewer would fix: "MLS leaders" (San Jose was tied for 1st with Vancouver), "all-time" (the data starts in 2013), and a typo ("23th"). The current verifier flags the first two. It does not catch the typo, which is left to human review.

## How to run

```bash
git clone https://github.com/randomdrth/mls-matchday-desk
cd mls-matchday-desk
uv sync

# Fetch and cache ASA data (run once; only script that calls the API)
uv run python scripts/build_cache.py

# Print facts for a fixture
uv run matchday facts 7VqGXPjeQv

# Generate notes
uv run matchday notes 7VqGXPjeQv --model large
```

For MCP server setup in Claude Desktop, see [docs/MCP.md](docs/MCP.md).

Requires Python 3.11+, [uv](https://github.com/astral-sh/uv), and [Ollama](https://ollama.com) with `qwen3.5:4b`, `qwen3.5:9b`, and `nomic-embed-text`. Copy `.env.example` to `.env` and set the model tags after running `ollama list`.

## Data

Stats from [American Soccer Analysis](https://www.americansocceranalysis.com) via the
[`itscalledsoccer`](https://github.com/American-Soccer-Analysis/itscalledsoccer) Python client (MIT license). Per-game stats cover 2025-26; head-to-head history goes back to 2013. Raw ASA data is not redistributed. evals/results includes derived fact sentences cited by the evaluated claims, for reproducibility.

## Built with Claude Code

Built with [Claude Code](https://claude.ai/claude-code). See [CLAUDE.md](CLAUDE.md) for the working agreement and the commit history for a step-by-step record.
