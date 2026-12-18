# CLAUDE.md

Instructions for Claude Code working in this repo. Read SPEC.md first. SPEC.md says what to build; this file says how.

## Project in one paragraph
MLS Matchday Desk drafts pregame match notes for MLS communications staff. A deterministic fact engine computes storyline facts from a local cache of American Soccer Analysis data. An MCP server exposes typed tools. A LangGraph agent plans, retrieves facts, drafts structured claims, and a code-only verifier checks every claim against its cited facts. A human approves or edits before anything is final. The eval suite measures how well the verifier works and whether a verify-revise loop lets a small local model match a larger one.

## Working agreement
- Follow the build plan in SPEC.md section 14, one step at a time, in order.
- At each step marked CHECKPOINT: stop, summarize what was built, show key outputs (test results, sample output, numbers), list open questions, and wait for the user.
- Finish each step with passing tests and exactly one commit. Conventional commit messages (`feat:`, `fix:`, `test:`, `docs:`, `chore:`), subject under 72 characters, body explaining why when useful.
- After each step's commit, run git push. Never amend or rebase a commit that has been pushed; make a new fix commit instead. Never force-push. If a push is rejected, stop and report git log --oneline main..origin/main and git log --oneline origin/main..main.
- If something in SPEC.md looks wrong or impossible, say so and propose a change. Do not silently deviate.
- Prefer the smallest working version, then improve. Do not build stretch items until the user asks.

## Commands
```bash
uv sync                                   # install
uv run pytest -q                          # tests
uv run ruff check . && uv run ruff format .
docker compose up -d db                   # Postgres + pgvector
uv run python scripts/build_cache.py      # the ONLY script that calls the ASA API
uv run matchday facts <fixture_id>
uv run matchday notes <fixture_id> [--model small|large] [--loop/--no-loop] [--no-review] [--experiment TAG] [--seed N]
uv run matchday review <run_id> [--approve | --reject] [--edit CLAIM_ID "new text"] [--drop CLAIM_ID] [--reviewer NAME]
uv run matchday review <run_id> --interactive  # the only mode that prompts
uv run matchday-mcp                       # MCP server, stdio
uv run uvicorn matchday.api.app:app --reload
uv run python evals/run_experiment.py --tag e4_small_loopoff_s42  # one E4 chunk, 20 runs; see evals/EXPERIMENT.md
uv run python evals/export_claims.py      # runs/ -> evals/results/claims_*.jsonl (dev and held-out)
uv run python evals/export_claims.py --experiment e4  # needs all 160 E4 runs
uv run python evals/export_claims.py --experiment demo  # runs tagged demo -> claims_demo.jsonl, one commit
uv run python evals/make_review_e4.py     # claims_e4.jsonl -> review_e4_*.csv, never overwrites
uv run python evals/report.py             # reads only evals/results/
uv run python evals/scan_binding.py       # binding error scan, reads only evals/results/
uv run matchday site build                # static demo site -> site/, committed files only
```
Keep this list current when commands change.

## Stack and conventions
- Python 3.11+, managed with uv. Add dependencies with `uv add`, never pip. Justify each new dependency in the commit body.
- Package lives in `src/matchday/`. Layout per SPEC.md section 13.
- Pydantic v2 for every data shape that crosses a boundary (tool inputs and outputs, facts, claims, run logs, API bodies).
- Configuration through `matchday/config.py` (pydantic-settings) reading `.env`. No hardcoded model tags, URLs, paths or prices.
- polars for data work. Type hints everywhere. Small, pure functions where possible.
- ruff for lint and format. pytest for tests. Tests never touch the network.

## Hard rules
1. **Cache only.** Only `scripts/build_cache.py` calls the ASA API. Everything else reads Parquet in `data/`.
2. **As-of always.** Every stat function and every MCP stat tool takes a required `as_of` and uses only games with `date_time_utc < as_of`. No defaults. The leakage test must stay green.
3. **No LLM in the fact engine or the verifier.** Both are deterministic code. The LLM only plans, drafts and revises.
4. **Typed facts in, never prose.** The model receives Fact objects (text, values, display, qualifiers), not summaries written by another model.
5. **Do not touch eval definitions to improve numbers.** Never change metrics, fixture sets, mutation operators, thresholds or seeds to make results look better. If a definition is wrong, stop and raise it with the user. Report bad results as they are.
6. **Inspect, don't guess.** For `itscalledsoccer` methods, check signatures with `inspect.signature` and real responses before using them. Record findings in `docs/DATA_NOTES.md`.
7. **Never commit** `.env`, `data/`, `runs/`, model files, or any API key. Check `git status` before each commit.
8. **No "all-time" in fact text.** The data starts in 2013. Use "since 2013."

## Local models (Ollama)
- Ollama runs on the host Mac, not in Docker. From containers use `http://host.docker.internal:11434`.
- Model tags come from `.env` (`MODEL_SMALL`, `MODEL_LARGE`, `EMBED_MODEL`). Confirm with `ollama list`. If a tag is missing, tell the user; do not substitute another model silently.
- Always set `num_ctx` explicitly (start at 8192). Never rely on Ollama's default context, which can silently cut off tool results.
- Qwen 3.5 thinks before answering by default, which adds hundreds of hidden tokens per call. Disable thinking (`think=False` / `reasoning=False`) for all agent and eval calls, controlled by `MODEL_THINK` in `.env` (default false). Log the setting in every run record.
- Eval runs: temperature 0 and a fixed seed.
- Structured output via JSON schema. On a validation failure, retry once with the error message, then record a parse failure. Never loosen the schema to make a model pass.
- The machine is a 24 GB MacBook Air. Do not load two models at once. Before long runs, time 2 to 3 runs and report the projected total.

## Agent and MCP
- The agent calls tools through the MCP server via `langchain-mcp-adapters`. It does not import the data layer directly. This keeps the MCP server the single reusable interface.
- MCP tool docstrings must say what the tool returns and what a healthy response looks like.
- Tool errors return a typed error object with a clear message. Ambiguous entity names return candidates, not a guess.
- LangGraph: SQLite checkpointer, `interrupt` for human review, max 2 revise rounds, loop on/off controlled by config.

## Verifier
- Error types follow SPEC.md 9.1: CITATION, RETRIEVAL_IRRELEVANT, NUMBER, NAME, CONTEXT, UNSUPPORTED.
- Each check gets unit tests with a passing and a failing example.
- Number extraction covers digits, decimals, percents, signed values (+4.2), ordinals (3rd) and spelled numbers one to twenty. Match against `values` and `display` after rounding to display precision.
- Names are matched with a lexicon built from cached team and player names plus aliases. No fuzzy LLM matching.

## Logging and evals
- Every agent run appends one JSONL record to `runs/` (schema in `tracking/runlog.py`). Eval tables are computed from these logs only.
- Log token counts per LLM call from the model's usage metadata, plus node timings.
- Eval fixture set lives in `evals/fixtures.json` (seed 42). Do not regenerate it once created. The same holds for `evals/fixtures_heldout.json` (seed 43) and `evals/fixtures_experiment.json` (seed 44).
- `evals/report.py` writes `evals/results/REPORT.md`. README numbers must match it exactly.

## Testing expectations
- Fact generators: tests against a small synthetic games table with hand-computed answers.
- Leakage test: for all eval fixtures, every fact's source games are strictly before kickoff.
- MCP tools: in-process tests for valid output, bad input and ambiguous names.
- Verifier: one passing and one failing test per error type.
- Agent: one smoke test with a stub LLM that returns a fixed NotesDraft (no Ollama needed in CI).

## Writing style (README, docs, commit messages, UI text)
- Direct, specific, short sentences. No em dashes. No hype words ("revolutionary," "seamless," "cutting-edge," "production-ready," "novel").
- Describe the assumed user workflow as an assumption.
- State limitations plainly.

## When stuck
- If a step takes much longer than planned, stop and report with options from the cut list in SPEC.md 4.4.
- If data needed by a fact type is missing, follow the decision rule in SPEC.md 5.3 and note it in `docs/DATA_NOTES.md`.

## Building for the roadmap
- Read docs/ROADMAP.md for the long-term direction and follow the design rules in SPEC.md section 18 in every step.
- Do not build roadmap features unless the user asks.
- If a step's design would make a roadmap item harder later, say so in your plan and propose the cheaper design.
