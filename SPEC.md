# MLS Matchday Desk: Project Spec

Status: v1, written Dec 11, 2026. Owner: Dhruth.
Build window: 2 days. This file is the source of truth for what to build. CLAUDE.md is the source of truth for how to build it.

---

## 1. One-line summary

A local-first AI agent that drafts **pregame match notes** for MLS communications staff, where **every factual claim is checked by code against the data**, and a measured answer to one question:

> **Can a code-verified revise loop make a small local model as reliable as a larger one for factual sports notes?**

---

## 2. Why this exists

### 2.1 Context
- MLS ran a test of AI-written match recaps in fall 2025. They were published without editorial review and were criticized for quality. A league spokesperson said any wider rollout would have a human review each recap before publishing.
- In 2026, MLS named WWT its technology partner, with a focus on content discovery, personalization and operational efficiency.
- The MLS AI Engineer job description stresses evaluation-driven development, reusable AI capabilities, human approval mechanisms, and quality, latency and cost tradeoffs.

### 2.2 Thesis
The bottleneck for AI sports content at scale is **trust, not generation**. Any LLM can write notes. The hard part is producing notes that are safe to publish, with a review step fast enough to be worth doing.

### 2.3 Primary user (assumed workflow, stated as an assumption)
**League or club communications staff who prepare pregame game notes.** Before each match they compile stats and storylines for both teams. Broadcasters, reporters and social teams use the notes. Errors are costly because notes get read on air and reprinted.

Job to be done:
> Before every match, surface the most interesting stats and storylines for both teams, with every fact verified against the data, so I review and approve in minutes instead of compiling from scratch.

This workflow is inferred from common practice in US pro sports, not from inside knowledge of MLS. The README must label it "Assumed user and workflow."

Secondary beneficiaries: broadcasters and reporters (readers of the notes). We build no interface for them.
Not the user: fans. No personalization, no consumer app.

### 2.4 Why pregame notes, not recaps
- Our data (American Soccer Analysis API) has scores, xG, xPass, goals added and per-player totals. It has **no event timeline** (no goal minutes, no VAR, no narrative moments). Recaps built on it would read flat.
- Pregame notes draw on form, head-to-head, season-to-date totals and history. The data covers all of these.
- Notes are fact-dense, so verification matters most here.
- Notes help the person responsible for the facts. They do not replace writers or publish to fans.

---

## 3. Prior work and positioning

We do not claim the idea is new. Know the landscape:

| Prior work | What it does | How we differ |
|---|---|---|
| Stats Perform Opta Live / OptaAI Studio | Commercial storyline and insight tools for broadcasters, built on Opta data | Closed. We publish a verification layer and its measured error rates |
| FOX Sports + AWS (SageMaker NLG) | Fine-tuned T5 to turn template stats into commentator storylines | Template-trained generation. No claim-level verification |
| WMT "The Six" | Automated recaps for college comms teams | Recaps, not verified notes |
| ESPN / AP AI recaps | AI recaps with human editor review | ESPN's 2024 rollout still shipped a wrong date and a wrong team record. Human review alone missed errors |
| Open-source soccer MCP servers (API-Football wrappers etc.) | Thin API wrappers for LLM clients | Ours adds entity resolution, as-of correctness, computed storyline facts, typed output schemas |
| Data-to-text accuracy research (Thomson and Reiter gold-standard protocol; RotoWire; Sundararajan, Sripada and Reiter 2025 "Input Matters") | Error taxonomies for generated sports text. Structured input reduces factual errors | We adopt their error categories and feed the model typed facts, never prose. Mutation testing follows the FEVER style |

**What this project adds:**
1. Claim-level verification by code, plus measured precision and recall of that verifier by error type.
2. An open, reusable MCP data layer for MLS with as-of correctness and typed outputs.
3. A measured quality, cost and latency comparison of small local open-weight models, with and without the verify-revise loop.
4. Error attribution by pipeline stage, so a team knows where to invest next.

Sources:
- https://awfulannouncing.com/mls/ai-generated-match-recaps-criticism.html
- https://www.wwt.com/news/mls-partnership-shows-how-ai-could-shape-sports-fandom
- https://www.statsperform.com/opta-live/
- https://aws.amazon.com/blogs/machine-learning/enhance-sports-narratives-with-natural-language-generation-using-amazon-sagemaker
- https://wmt.digital/blog/the-six-blog
- https://frontofficesports.com/article/espn-ai-generated-soccer-lacrosse/
- https://arxiv.org/abs/2011.03992 (Thomson and Reiter, gold-standard accuracy methodology)
- https://arxiv.org/html/2510.21034v2 (Input Matters, 2025)
- https://aclanthology.org/W19-8639.pdf (RotoWire-FG)

---

## 4. Scope

### 4.1 In scope (must ship)
1. **Data layer:** Local Parquet cache of ASA data. Name-to-ID entity resolution. As-of filtering (no data from on or after kickoff).
2. **Storyline fact engine:** Deterministic code that computes candidate facts for a fixture. No LLM.
3. **MCP server:** Typed tools over the data layer and fact store. Usable by our agent and by Claude Desktop with no extra code.
4. **Retrieval:** Storyline index in Postgres + pgvector with local embeddings, hybrid ranking (similarity + salience), metadata filters.
5. **Agent:** LangGraph flow: load fixture, plan, retrieve, draft (structured claims), verify, revise (max 2), human review interrupt, finalize.
6. **Verifier:** Deterministic, code only. Checks every claim against its cited facts.
7. **Evals:** Tool unit tests, golden Q&A, mutation test of the verifier, the 2x2 model experiment, error attribution by stage, retrieval check.
8. **Human review:** FastAPI endpoints plus a one-page review UI. Editor actions saved as feedback data.
9. **Observability:** Per-run JSONL log (tokens, latency, verification results). Optional Phoenix tracing.
10. **Packaging:** docker compose for Postgres; API runs via uv locally or in compose.

### 4.2 Stretch (only after everything above works)
- One hosted-model row in the results table (Anthropic or OpenAI), behind a hard budget cap.
- A larger local model (~27B) on a single fixture as a bonus data point.
- Cloud Run deploy of the API.
- Postgame notes.

### 4.3 Out of scope
Fans, personalization, video or multimodal, live data, document RAG over rulebooks, fine-tuning, auth.

### 4.4 Cut list (if behind schedule, cut in this order)
1. pgvector: keep the in-memory retriever behind the same interface.
2. Review UI: use the CLI approval prompt instead (still satisfies human approval).
3. Golden Q&A eval: reduce to 15 questions.
4. Second model in the experiment.

**Never cut:** the verifier, the mutation eval, as-of correctness, the run log.

---

## 5. Data

### 5.1 Source
American Soccer Analysis public API via the `itscalledsoccer` Python client. Free, no auth, MIT-licensed client. Verified Dec 11, 2026: MLS games through Dec 6, 2026; 535 games in 2026; 2026 team xG table has 30 rows.

### 5.2 Rules
- Fetch once with `scripts/build_cache.py`. Write Parquet to `data/`. `data/` is gitignored. Do not redistribute ASA data.
- Everything downstream (fact engine, MCP tools, agent, evals, tests) reads the cache only. No live API calls outside the cache script.
- README credits American Soccer Analysis as the data source.

### 5.3 Step 0 data gate (first hour of Day 1)
Before writing the fact engine, inspect method signatures with `inspect.signature` and run small queries. Record results in `docs/DATA_NOTES.md`:
1. Do `get_team_xgoals` and `get_player_xgoals` support per-game splits (look for a `split_by_games`-style argument)? What columns come back?
2. Are player goals per game available?
3. Is goals added (g+) available per game or only per season?
4. What do `get_games` columns contain (scores, home/away ids, `knockout_game`, `status`)? Which value marks a completed match?
5. Team and player name fields for entity resolution (full names, abbreviations).

**Decision rule:**
- Per-game team xG available: xG facts are computed as-of from per-game rows.
- Not available: xG facts use the **prior season only**, labeled with the season in the fact text. Never use current-season totals for a pregame note (lookahead leakage).
- Same rule for player stats.

### 5.4 As-of correctness (non-negotiable)
Every pregame fact for fixture F uses only games with `date_time_utc < F.kickoff`. This is enforced in the data layer (`asof.py`), required as an argument by every MCP tool, and tested (see 9.1). This mirrors leakage-aware cohort design: a fact that uses the match it is previewing is a bug.

### 5.5 Fixture sets
- **Eval set:** 20 fixtures from the 2026 regular season where both teams have at least 8 prior 2026 games. Fixed seed 42. Saved to `evals/fixtures.json` so every run uses the same set.
- **Experiment set:** 20 other fixtures under the same rule, seed 44, excluding the eval, demo and held-out sets. Saved to `evals/fixtures_experiment.json` and used only for E4.
- **Demo set:** 3 fixtures, including the latest knockout game in the cache.

---

## 6. Storyline fact engine

### 6.1 Fact model (Pydantic v2)
```python
class EntityRef(BaseModel):
    kind: Literal["team", "player"]
    id: str
    name: str

class Fact(BaseModel):
    fact_id: str                 # stable: f"{fixture_id}:{fact_type}:{subject_id}:{short_hash}"
    fixture_id: str
    fact_type: FactType          # enum, see 6.2
    as_of: datetime              # fixture kickoff, exclusive
    subjects: list[EntityRef]
    text: str                    # canonical sentence rendered by code
    values: dict[str, int | float | str]
    display: dict[str, str]      # how each value is written in text, e.g. {"xg_diff": "+4.2"}
    qualifiers: list[str]        # e.g. ["home", "last 5", "2026 season"]
    salience: float              # 0 to 1, code-computed interestingness
    source: SourceRef            # table, filters, number of games used
```

### 6.2 Fact types (build 6 to 8; start with the first 5)
1. `TEAM_FORM`: W-D-L and goals for/against in last 5 matches.
2. `STREAK`: unbeaten, winless, winning, scoring or clean-sheet streak (length >= 3).
3. `HOME_AWAY_RECORD`: season-to-date record at home (home team) or away (away team).
4. `HEAD_TO_HEAD`: record in last N meetings and in all meetings in the dataset (2013 onward). Label "since 2013" in text.
5. `SEASON_RANK`: goals for/against and points to date, with league rank.
6. `XG_DELTA`: goals minus xG to date (over- or under-performance). Depends on the data gate.
7. `PLAYER_SCORING`: player goals to date and in last 5 appearances. Depends on the data gate.
8. `MILESTONE`: a player or team one or two away from a round number (e.g. 10 goals in a season, 100 MLS wins in the dataset). Label scope precisely.

### 6.3 Salience
Deterministic score per fact type, e.g. streak length, rank extremity (top 3 or bottom 3), distance to milestone, size of xG delta. Normalized to 0 to 1. Document the formula in code.

### 6.4 Scope language
"All-time" is forbidden in fact text because the dataset starts in 2013. Use "since 2013" or "in MLS play since 2013."

---

## 7. MCP server

Built with the official `mcp` Python SDK (FastMCP), stdio transport. Every tool has Pydantic input and output schemas and a docstring that says what a healthy response looks like.

| Tool | Input | Output |
|---|---|---|
| `resolve_entity` | name, kind | ranked candidates (id, name, score) |
| `list_fixtures` | date range, optional team | fixtures (fixture_id, home, away, kickoff, knockout) |
| `get_team_form` | team, as_of, n | last n results and summary |
| `get_head_to_head` | team_a, team_b, as_of, n | meetings and records |
| `get_team_season_stats` | team, season, as_of | to-date totals and ranks |
| `get_player_stats` | player, as_of, window | to-date and recent totals |
| `search_storylines` | fixture_id, query, k | ranked facts |
| `get_fact` | fact_id | one fact |

Rules:
- `as_of` is required on every stat tool. No default.
- Name inputs go through entity resolution. Ambiguous names return candidates, not a guess.
- Errors return a typed error object with a clear message, never a stack trace.

Reuse demo: a `claude_desktop_config.json` snippet in the README that runs `uv --directory <repo> run matchday-mcp`.

---

## 8. Agent

### 8.1 Graph (LangGraph)
```
load_fixture -> plan -> retrieve -> draft -> verify --(failures and rounds < 2 and loop on)--> revise -> verify
                                                   \--(otherwise)--> human_review (interrupt) -> finalize
```
- **plan (LLM):** outputs 3 to 5 angle queries (e.g. "home form", "rivalry", "attacking output", "milestones").
- **retrieve (code):** `search_storylines` per angle via MCP. Dedupe. Cap total facts at 40.
- **draft (LLM, structured output):** returns `NotesDraft`.
- **verify (code):** see section 9.
- **revise (LLM):** receives only the FAILED and UNSUPPORTED claims with reasons, plus the labeled facts. Must fix or drop each one. Verified claims are never sent. Claims that still fail after the last round stay in the draft for the reviewer. After `draft` and after each applied revise fix, code strips fact labels (F0, F1, ...) that the model wrote into claim text and records the count per round as `labels_stripped`. After `draft` and after each revise round, code removes duplicate claims (same text, ignoring case, whitespace and a trailing period), with the loop on or off. The first occurrence is kept, except that an already-verified claim beats a reworded copy. Counts go in the run record as `duplicates_removed`, separate from drops. The loop stops early when a round changes nothing, because the next round would send the same prompt. The loop is off by default (`LOOP_ENABLED`).
- **human_review:** LangGraph `interrupt`. Resumed by API or CLI with approve, reject, edit or drop. Edits are verified again by code. An edit or drop without approve leaves the run awaiting review. Evals pass `--no-review` (`review=False`), which skips the interrupt and records outcome "skipped".
- **finalize (code):** renders Markdown notes, writes the run log with the review outcome. A rejected run is logged but has no notes.
- Checkpointer: async SQLite saver at `runs/checkpoints.sqlite`, `thread_id` = `run_id` (simple, survives restarts).
- The agent reaches tools through the MCP server using `langchain-mcp-adapters`. It does not import the data layer directly.

### 8.2 Output schema
```python
class Claim(BaseModel):
    claim_id: str
    section: Literal["headline", "form", "head_to_head", "players", "context"]
    text: str            # one sentence, <= 280 chars
    fact_ids: list[str]  # facts that support this claim

class NotesDraft(BaseModel):
    fixture_id: str
    claims: list[Claim]  # 8 to 15 claims
```
A claim with an empty `fact_ids` list is allowed by the schema but is labeled UNSUPPORTED by the verifier.

### 8.3 Models
- Local via Ollama. Two models from the same family: `MODEL_SMALL` (~4B) and `MODEL_LARGE` (~9B). Exact tags set in `.env` after checking `ollama list`. Do not hardcode tags.
- Embeddings: a local embedding model via Ollama, tag set in `.env`.
- Provider abstraction in `agent/llm.py`: `ollama`, `anthropic`, `openai`, selected by config.
- Eval settings: temperature 0, fixed seed where supported, `num_ctx` set explicitly (start at 8192; Ollama's default observed on this machine is 4096), thinking disabled (`MODEL_THINK=false`). Thinking is held constant across all experiment conditions.
- Chosen models (verified Dec 13, 2026, Ollama 0.40.22, MLX runner): `MODEL_SMALL=qwen3.5:4b`, `MODEL_LARGE=qwen3.5:9b`, `EMBED_MODEL=nomic-embed-text`.
- Structured output uses JSON schema mode. On a parse failure, retry once with the validation error. Count parse failures as a metric.

---

## 9. Verifier and evaluation

### 9.1 Verifier (code only, no LLM)
For each claim, given its cited facts and the fixture:

| Check | Error type (Thomson and Reiter style) | Rule |
|---|---|---|
| Citation exists | CITATION | every fact_id exists and was retrieved for this fixture |
| Relevance | RETRIEVAL_IRRELEVANT | every cited fact's subjects include a fixture team or one of its players |
| Numbers | NUMBER | every number in the claim (digits, decimals, percents, ordinals, spelled one to twenty) matches a value in the cited facts' `values` or `display`, after rounding to display precision |
| Names | NAME | every team or player mentioned (lexicon match from the cache, with aliases) is a fixture team or a subject of a cited fact |
| Context | CONTEXT | qualifier groups ({home, away, road}, {last N, season, since 2013}, {wins, losses, draws, unbeaten, winless}, {scored, conceded}, {tied, sole}) in the claim do not conflict with the cited facts' qualifiers. A claim implying sole position ("leaders", "top of", "leads MLS") fails CONTEXT when the cited fact says "tied". |
| Support | UNSUPPORTED | claim has no fact_ids |

Statuses: VERIFIED, FAILED (with error types), UNSUPPORTED.

Known limitation, documented in the README: the verifier catches surface-checkable errors. Subtle semantic distortions with correct numbers, names and qualifiers can pass. The mutation eval measures exactly what it catches.

### 9.2 Evals

**E1. Tool and fact-engine tests (pytest, deterministic)**
- Fact generators tested against a small synthetic games table with hand-computed answers.
- **Leakage test:** for every fact in the eval fixtures, every source game is strictly before kickoff.
- MCP tools tested in-process: schema validity, error objects on bad input, ambiguous names.

**E2. Golden Q&A (tool execution)**
- 30 questions generated by code from templates over the eval fixtures, answers computed by code (e.g. "How many goals had X scored at home in 2026 before <date>?").
- A small ReAct agent over the same MCP tools answers them.
- Metrics: exact match (numeric tolerance per field), correct tool chosen, valid tool arguments.

**E3. Verifier mutation test (FEVER-style)**
- Start from claims the verifier marked VERIFIED in real runs.
- Mutation operators: NUMBER (perturb a value), NAME (swap in another valid team or player), CONTEXT (swap a qualifier, e.g. home to away), CITATION (point to a wrong or nonexistent fact), UNSUPPORTED (add a plausible claim with no citation).
- At least 50 mutations per operator.
- Metrics: recall per error type (mutations caught) and false-flag rate on unmutated verified claims.

**E4. The main experiment (2x2)**
- The full design, metric formulas and the definition of "match" are in `evals/EXPERIMENT.md`, committed before any E4 run.
- Conditions: {MODEL_SMALL, MODEL_LARGE} x {loop off, loop on}, on 20 new fixtures (`evals/fixtures_experiment.json`, seed 44). The dev and held-out sets shaped the verifier and the prompts, so E4 does not use them.
- Per condition: error rate in the final draft (FAILED + UNSUPPORTED claims over all claims), **verified claims per note**, claims dropped by revision, schema parse failure rate, latency per note, tokens per note.
- Verified claims per note is required so the loop cannot "win" by dropping everything.
- Two repeats per condition (model seeds 42 and 43), 160 runs in total.

**E5. Error attribution by stage**
For every FAILED or UNSUPPORTED claim in E4, assign the stage from the trace:
- RETRIEVAL: cited fact is irrelevant, or the claim needed a fact that was never retrieved
- CITATION: invalid or nonexistent fact_id
- GENERATION: claim misstates a correct cited fact (NUMBER, NAME, CONTEXT)
- DATA: the cited fact fails independent recomputation (should be zero if E1 passes)
Report counts by stage and model.

**E6. Retrieval check**
- Rule-defined "must-include" facts per fixture: any streak >= 4, head-to-head record, any milestone within 1, any rank in top 3 or bottom 3.
- Compare ranking methods: salience only, similarity only, hybrid.
- Metrics: recall of must-include facts at k = 20 and 40.

### 9.3 Results report
`evals/report.py` writes `evals/results/REPORT.md` with the E4 table first, then E3, E5, E2, E6. The README copies the E4 table and links to the report.

| Model | Loop | Error rate | Verified claims/note | Parse failures | Latency/note | Tokens/note |
|---|---|---|---|---|---|---|

---

## 10. Human review

- `POST /notes` with fixture_id: runs the graph to the interrupt, returns run_id, draft, and per-claim verification.
- `GET /notes/{run_id}`: current state.
- `POST /notes/{run_id}/review` with an optional decision (approve, reject), edited claims and dropped claim IDs: resumes the graph.
- Review page (single HTML file served by FastAPI): each claim shows green (VERIFIED), red (FAILED, with reasons) or amber (UNSUPPORTED), plus the cited fact text. Buttons for approve, edit, drop, reject.
- Every editor action is appended to `runs/feedback.jsonl`: run_id, fixture_id, claim_id, section, action, text and verifier status before and after, override, cited facts (ID, type, salience), timestamp, reviewer. Approve and reject add one row per claim. This is the feedback-loop dataset.
- A reviewer can approve a claim that fails verification. The override is recorded in the feedback row and the run record.
- An edit changes a claim's text, not its citations. An edit that adds a fact from an uncited source fails verification and needs an override.
- `reviewer` comes from `matchday review --reviewer NAME` (default `unspecified`). Rows with reviewer `smoke_test` come from testing the tool, not from editorial judgment. Exclude them from any learning.
- CLI fallback: `matchday review <run_id>` with the same actions. It prompts only with `--interactive`.

---

## 11. Observability

- **Run log (required):** one JSONL record per run in `runs/` with run_id, fixture_id, model, loop flag, node timings, token counts per LLM call (from Ollama usage metadata), verification summary, final claims. Every eval table is computed from these logs.
- **Tracing (optional):** Arize Phoenix running locally with OpenInference LangChain instrumentation, behind `TRACING=phoenix`. No account needed.
- **Hosted-model cost guard (stretch):** before any hosted run, estimate cost from logged token counts times prices set manually in `.env`. Refuse to run if the estimate exceeds `BUDGET_USD`. No prices hardcoded.

---

## 12. Stack

| Layer | Choice |
|---|---|
| Language and env | Python 3.11+, uv (pyproject.toml + uv.lock) |
| Data | itscalledsoccer, polars, Parquet |
| Schemas | Pydantic v2, pydantic-settings |
| MCP | official `mcp` SDK (FastMCP), stdio |
| Agent | LangGraph, langchain-mcp-adapters, langchain-ollama (+ anthropic, openai optional) |
| Retrieval | Postgres 16 + pgvector (Docker image `pgvector/pgvector:pg16`), psycopg 3 |
| Models | Ollama on the host Mac (Metal). Not inside Docker |
| API | FastAPI, uvicorn, Jinja2 (one template) |
| CLI | Typer, entry point `matchday` |
| Tests and lint | pytest, ruff |
| Tracing | arize-phoenix + openinference-instrumentation-langchain (optional) |

Note: Docker on a Mac cannot use the GPU, so Ollama runs on the host. Containers reach it at `http://host.docker.internal:11434`.

---

## 13. Repo layout

```
mls-matchday-desk/
  SPEC.md  CLAUDE.md  README.md
  pyproject.toml  uv.lock  .env.example  .gitignore
  docker-compose.yml  Dockerfile
  docs/DATA_NOTES.md
  src/matchday/
    config.py                # pydantic-settings
    cli.py                   # Typer app
    data/   asa_cache.py  entities.py  asof.py
    facts/  models.py  engine.py  salience.py  generators/
    index/  embed.py  store.py  retriever.py   # Retriever interface: InMemory and Pgvector
    mcp_server/  server.py  schemas.py
    agent/  llm.py  state.py  prompts.py  nodes.py  graph.py
    verify/  extract.py  verifier.py  taxonomy.py
    api/    app.py  templates/review.html
    tracking/ runlog.py
  scripts/  build_cache.py  build_facts.py  build_index.py
  evals/    fixtures.json  golden.py  mutations.py  run_qa.py  run_experiment.py
            run_mutation.py  run_retrieval.py  attribution.py  report.py  results/
  tests/
  data/  runs/               # gitignored
```

---

## 14. Build plan

Each step ends with tests passing and one commit. **CHECKPOINT** means stop and report to the PM chat before continuing.

### Day 1: data to working agent
| # | Step | Done when |
|---|---|---|
| 0 | Tooling: pyproject, ruff, pytest, .env.example, .gitignore, compose with Postgres | `uv run pytest` runs; `docker compose up -d db` works |
| 1 | Data gate + cache | `docs/DATA_NOTES.md` answers 5.3; Parquet files in `data/`. **CHECKPOINT** |
| 2 | Entities + as-of layer | name resolution and as-of filter tested |
| 3 | Fact engine (first 5 types, then more) + salience | generator tests and leakage test pass; `matchday facts <fixture>` prints facts |
| 4 | MCP server | in-process tool tests pass; works in Claude Desktop. **CHECKPOINT** |
| 5 | LLM layer + agent, loop off, in-memory retriever | `matchday notes <fixture>` writes a draft and a run log. **CHECKPOINT** (share one sample note) |

### Day 2: trust, evals, review
| # | Step | Done when |
|---|---|---|
| 6 | Verifier + taxonomy | unit tests per error type pass |
| 7 | Mutation eval (E3) | per-type recall and false-flag rate in results. **CHECKPOINT** |
| 8 | pgvector index + retriever swap + E6 | same interface; E6 numbers in results |
| 9 | Revise loop + human interrupt + checkpointer | loop on/off flag works; CLI review resumes graph |
| 10 | E4 experiment + E2 Q&A + E5 attribution + report | `REPORT.md` generated. Start long runs early; they can run overnight. **CHECKPOINT** |
| 11 | FastAPI + review page | end-to-end review in browser |
| 12 | README + demo script | README matches results exactly. **CHECKPOINT** |
| 13 | Static demo site: export run records to static HTML (pick a fixture, claims colored by verification status, click a claim to see its cited facts, eval tables), published with GitHub Pages and linked from the README | site loads in a private browser window. **CHECKPOINT** |

Runtime estimate for E4: 20 fixtures x 4 conditions x 2 repeats = 160 runs. The runner prints a projection after the first 2 runs of each chunk.

---

## 15. Definition of done

- A fresh clone plus documented commands reproduces the cache, facts, index and a notes run.
- `uv run pytest` passes, including the leakage test.
- `evals/results/REPORT.md` exists and every number in the README traces to it.
- The MCP server works in Claude Desktop.
- A 2 to 3 minute demo video shows: generate notes for a fixture, the review page with green/red/amber claims, one edit, the results table, and the MCP server used from Claude Desktop.

---

## 16. README outline (engineering first, not research first)

1. What it is (2 sentences) and a GIF or screenshot of the review page
2. Assumed user and workflow
3. Results table (E4) and two sentences on what it shows, including any negative result
4. How it works (diagram: data, facts, MCP, agent, verifier, review)
5. Evals (E1 to E6, one line each, link to REPORT.md)
6. Run it (commands)
7. Use the MCP server from Claude Desktop
8. Limitations (verifier scope, as-of assumptions, data coverage, small eval set)
9. Prior work
10. Built with Claude Code (CLAUDE.md, commit history)
11. Data credit: American Soccer Analysis

## 17. Claims policy

- Report numbers exactly as measured on the 20-fixture eval set. Never generalize beyond it.
- Report negative or mixed results plainly.
- Do not say "production-ready" or "novel." Say "measured," "local-first," "verified against the data."
- Do not describe MLS internal workflows as fact.

## 18. Building for the roadmap

docs/ROADMAP.md holds the long-term direction: number-safe generation, live matchday mode, verified Spanish notes, a second league, salience learned from editor feedback. Do not build roadmap features until asked. Do design the core so they can be added without rewrites:

1. **Stable fact value keys.** Each fact type's `values` keys are documented in one registry and never renamed. Number-safe generation will reference them as slots, e.g. `{F3.wins}`.
2. **League as configuration.** The league code (`mls`) and display name ("MLS") come from config, not string literals in generators, the verifier or prompts. A second league should need config plus a cache run, not code changes.
3. **Language-specific text in one place.** Fact text templates, qualifier lexicons and spelled-number tables live in one table per language (English now). No English literals scattered through verifier logic.
4. **Self-contained run records.** Each run record holds everything needed to render the notes without `data/`: fixture header, claims, per-claim verification, and the text of every cited fact. The review page and the static demo site render from run records alone.
5. **Unattended CLI.** Every command runs without prompts unless a flag asks for them, returns a non-zero exit code on failure, and is safe to re-run. Live matchday mode will call these on a schedule.
6. **One template, two outputs.** The review page (step 11) and the static demo site (step 13) share one rendering template.
