"""
Mutation eval (E3): measures verifier recall by error type.

Usage:
  uv run python evals/run_mutation.py [--phase base|mutate|review|all] [--yes]
    [--fixtures-file PATH] [--experiment NAME]
    [--sample-n N] [--sample-seed S] [--out-suffix STR]
    [--git-sha SHA]

Phases:
  base    Run notes jobs and tag them with --experiment.
          --fixtures-file   Path to fixtures JSON (default: evals/fixtures.json).
                            Key "eval" is used; for heldout files key "heldout" is
                            also accepted.
          --experiment      Tag applied to each run record (default: mutation_base).
          Times the first 2 runs and reports projected total before continuing.
  mutate  Load base runs by experiment, apply 7 mutation operators, re-verify,
          write mutation{out_suffix}.json.  Does NOT write review CSVs; run
          --phase review for those.
          --experiment      Filter runs by this tag (default: mutation_base).
          --out-suffix      Appended to output file names (default: "").
  review  Re-verify base runs and write review CSVs (no mutation operators).
          --experiment      Filter runs by this tag (default: mutation_base).
          --sample-n        VERIFIED claims to sample for review_sample CSV
                            (default: 30).
          --sample-seed     RNG seed for sampling (default: 42).
          --out-suffix      Appended to output CSV file names (default: "").
  all     base then mutate (uses defaults for each phase).

Outputs:
  evals/results/mutation{out_suffix}.json
  evals/results/review_flagged{out_suffix}.csv
  evals/results/review_sample{out_suffix}.csv
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import sys
import time
import uuid
from pathlib import Path
from random import Random
from typing import Any

REPO = Path(__file__).parent.parent
_DEFAULT_FIXTURES_FILE = REPO / "evals" / "fixtures.json"
RUNS_FILE = REPO / "runs" / "runs.jsonl"
RESULTS_DIR = REPO / "evals" / "results"

_DEFAULT_EXPERIMENT = "mutation_base"
SEED = 42  # fixed seed for mutation operators


# ---------------------------------------------------------------------------
# Number helpers (mirrors extract.py but also returns spans)
# ---------------------------------------------------------------------------

from matchday.verify.extract import (  # noqa: E402
    _MASTER_RE,
    _SPELLED,
    _SPELLED_ORDINALS,
    _SPELLED_ORDINALS_RE,
    _SPELLED_RE,
)
from matchday.verify.verifier import (  # noqa: E402
    _build_name_lexicon,
    _fact_supported_numbers,
    _numbers_match,
)


def _number_spans(text: str) -> list[tuple[float, int, int]]:
    """Return [(value, start, end)] for all number tokens in text."""
    results: list[tuple[float, int, int]] = []
    seen_starts: set[int] = set()

    for m in _MASTER_RE.finditer(text):
        gd = m.groupdict()
        val: float | None = None
        if gd["signed"] is not None:
            val = float(gd["signed"])
        elif gd["percent"] is not None:
            val = float(gd["percent"])
        elif gd["ordinal"] is not None:
            val = float(gd["ordinal"])
        elif gd["record"] is not None:
            val = float(gd["record"])
        elif gd["decimal"] is not None:
            val = float(gd["decimal"])
        elif gd["integer"] is not None:
            val = float(gd["integer"])
        if val is not None and m.start() not in seen_starts:
            results.append((val, m.start(), m.end()))
            seen_starts.add(m.start())

    for m in _SPELLED_RE.finditer(text):
        if m.start() not in seen_starts:
            results.append((float(_SPELLED[m.group(1).lower()]), m.start(), m.end()))
            seen_starts.add(m.start())

    for m in _SPELLED_ORDINALS_RE.finditer(text):
        if m.start() not in seen_starts:
            results.append((float(_SPELLED_ORDINALS[m.group(1).lower()]), m.start(), m.end()))
            seen_starts.add(m.start())

    results.sort(key=lambda x: x[1])
    return results


def _supported_set(cited_facts: list[dict]) -> set[float]:
    s: set[float] = set()
    for f in cited_facts:
        s.update(_fact_supported_numbers(f))
    return s


def _fmt_replacement(original: float, replacement: float) -> str:
    """Format replacement number to match the precision of the original."""
    orig_str = str(original)
    if "." in orig_str:
        decimals = len(orig_str.split(".")[1].rstrip("0") or "0")
    else:
        decimals = 0
    # If original was an integer, format replacement as integer too
    if decimals == 0 and replacement == int(replacement):
        return str(int(replacement))
    return f"{replacement:.{max(decimals, 1)}f}"


def _replace_span(text: str, start: int, end: int, replacement: str) -> str:
    return text[:start] + replacement + text[end:]


# ---------------------------------------------------------------------------
# Mutation operators
# ---------------------------------------------------------------------------


def mutate_NUMBER(claim: dict, cited_facts: list[dict]) -> tuple[dict | None, bool]:
    """Return (mutated_claim, collision) or (None, False) if not applicable.

    Replacement is the nearest plausible wrong value not already in cited facts:
    - integers: try N+1, N-1, N+2, N-2, ...
    - decimals: try N+0.1, N-0.1, N+0.2, N-0.2, ...
    collision=True if N+1 (or N+0.1) was already in the supported set.
    """
    supported = _supported_set(cited_facts)
    spans = _number_spans(claim["text"])

    for val, start, end in spans:
        if not _numbers_match(val, supported):
            continue  # number not in cited facts, skip

        # Determine step size based on whether value is integer or decimal
        is_decimal = (val != int(val)) or ("." in claim["text"][start:end])
        step = 0.1 if is_decimal else 1.0

        # Try candidates: +step, -step, +2*step, -2*step, ...
        replacement: float | None = None
        collision = False
        for mult in range(1, 20):
            for sign in (+1, -1):
                candidate = round(val + sign * mult * step, 2)
                if candidate <= 0 and not is_decimal:
                    continue  # skip non-positive integer replacements
                in_facts = _numbers_match(candidate, supported)
                if mult == 1 and sign == 1 and in_facts:
                    collision = True  # first candidate (N+step) collided
                if not in_facts:
                    replacement = candidate
                    break
            if replacement is not None:
                break

        if replacement is None:
            continue

        new_text = _replace_span(claim["text"], start, end, _fmt_replacement(val, replacement))
        mutated = dict(claim)
        mutated["text"] = new_text
        return mutated, collision

    return None, False


def mutate_NAME(
    claim: dict,
    cited_facts: list[dict],
    fixture: dict,
    store,
    rng: Random,
) -> dict | None:
    """Replace the first cited-subject name with a random non-fixture entity."""
    lexicon = _build_name_lexicon(store)
    if not lexicon:
        return None

    fixture_team_ids = {fixture.get("home_team_id"), fixture.get("away_team_id")}
    cited_subject_ids: set[str] = set()
    for f in cited_facts:
        for s in f.get("subjects", []):
            cited_subject_ids.add(s.get("id", ""))

    text = claim["text"]

    # Find the first lexicon name that appears in the claim AND is a cited subject
    for name, kind, eid in sorted(lexicon, key=lambda x: -len(x[0])):
        if len(name) < 2:
            continue
        if eid not in cited_subject_ids:
            continue
        pattern = re.compile(r"\b" + re.escape(name) + r"\b", re.IGNORECASE)
        if not pattern.search(text):
            continue

        # Find a replacement entity of the same kind
        candidates = [
            (n, k, e)
            for n, k, e in lexicon
            if k == kind
            and e not in fixture_team_ids
            and e not in cited_subject_ids
            and len(n) >= 2
        ]
        # Dedupe by entity id, prefer the full name
        seen_eids: set[str] = set()
        deduped: list[tuple[str, str, str]] = []
        for n, k, e in sorted(candidates, key=lambda x: -len(x[0])):
            if e not in seen_eids:
                deduped.append((n, k, e))
                seen_eids.add(e)

        if not deduped:
            continue

        replacement_name, _, _ = rng.choice(deduped)
        new_text = pattern.sub(replacement_name, text, count=1)
        mutated = dict(claim)
        mutated["text"] = new_text
        return mutated

    return None


# CONTEXT mutation patterns in priority order: (pattern, replacement)
# Sub-types:
#   1. since 2013 -> all-time  (absolute rule; always caught)
#   2. tied for Nth -> leads MLS  (sole+tied rule; caught when fact says "tied")
#   3. last 5 -> this season / this season -> last 5  (window; partially caught)
#   4. home -> away / away -> home  (location; caught for HOME_AWAY_RECORD facts)
_CONTEXT_PATTERNS: list[tuple[str, str]] = [
    (r"\bsince 2013\b", "all-time"),
    (r"\btied for \w+\b", "leads MLS"),
    (r"\blast 5\b", "this season"),
    (r"\bthis season\b", "last 5"),
    (r"\bat home\b", "away from home"),
    (r"\baway from home\b", "at home"),
    (r"\bhome\b", "away"),
    (r"\baway\b", "home"),
]


def mutate_CONTEXT(claim: dict) -> dict | None:
    """Apply the first matching qualifier swap."""
    text = claim["text"]
    for pattern, replacement in _CONTEXT_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            new_text = re.sub(pattern, replacement, text, count=1, flags=re.IGNORECASE)
            mutated = dict(claim)
            mutated["text"] = new_text
            return mutated
    return None


def mutate_CITATION(claim: dict, rng: Random) -> dict:
    """Replace first fact_id with a fake id."""
    fact_ids = list(claim.get("fact_ids", []))
    fake_id = f"fake-fact-id-{uuid.UUID(int=rng.getrandbits(128))}"
    if fact_ids:
        fact_ids[0] = fake_id
    mutated = dict(claim)
    mutated["fact_ids"] = fact_ids
    return mutated


def mutate_UNSUPPORTED(claim: dict) -> dict:
    """Remove all citations."""
    mutated = dict(claim)
    mutated["fact_ids"] = []
    return mutated


def mutate_TEAM_SWAP(
    claim: dict,
    fixture: dict,
    store,
) -> dict | None:
    """Swap home and away team names throughout the claim."""
    lexicon = _build_name_lexicon(store)
    home_id = fixture.get("home_team_id", "")
    away_id = fixture.get("away_team_id", "")

    home_names = sorted(
        [n for n, k, e in lexicon if k == "team" and e == home_id],
        key=len,
        reverse=True,
    )
    away_names = sorted(
        [n for n, k, e in lexicon if k == "team" and e == away_id],
        key=len,
        reverse=True,
    )

    if not home_names or not away_names:
        return None

    text = claim["text"]
    # Check that both teams appear
    home_found = any(
        re.search(r"\b" + re.escape(n) + r"\b", text, re.IGNORECASE) for n in home_names
    )
    away_found = any(
        re.search(r"\b" + re.escape(n) + r"\b", text, re.IGNORECASE) for n in away_names
    )
    if not home_found or not away_found:
        return None

    # Swap: use a placeholder to avoid double-replacement
    PLACEHOLDER_H = f"__HOMETEAM_{uuid.uuid4().hex[:8]}__"
    PLACEHOLDER_A = f"__AWAYTEAM_{uuid.uuid4().hex[:8]}__"

    new_text = text
    for n in home_names:
        new_text = re.sub(
            r"\b" + re.escape(n) + r"\b", PLACEHOLDER_H, new_text, flags=re.IGNORECASE
        )
    for n in away_names:
        new_text = re.sub(
            r"\b" + re.escape(n) + r"\b", PLACEHOLDER_A, new_text, flags=re.IGNORECASE
        )

    # Replace placeholders with the other team's primary name
    primary_home = home_names[0]
    primary_away = away_names[0]
    new_text = new_text.replace(PLACEHOLDER_H, primary_away)
    new_text = new_text.replace(PLACEHOLDER_A, primary_home)

    mutated = dict(claim)
    mutated["text"] = new_text
    return mutated


def mutate_NUMBER_SWAP(
    claim: dict,
    cited_facts: list[dict],
) -> dict | None:
    """Swap the first two distinct supported numbers in the claim text."""
    supported = _supported_set(cited_facts)
    spans = _number_spans(claim["text"])

    # Find first two distinct supported numbers (by value)
    found: list[tuple[float, int, int]] = []
    for val, start, end in spans:
        if _numbers_match(val, supported):
            if not found or val != found[0][0]:
                found.append((val, start, end))
        if len(found) == 2:
            break

    if len(found) < 2:
        return None

    v1, s1, e1 = found[0]
    v2, s2, e2 = found[1]

    # Replace from right to left to preserve spans
    new_text = claim["text"]
    new_text = _replace_span(new_text, s2, e2, _fmt_replacement(v2, v1))
    new_text = _replace_span(new_text, s1, e1, _fmt_replacement(v1, v2))

    mutated = dict(claim)
    mutated["text"] = new_text
    return mutated


# ---------------------------------------------------------------------------
# Base phase: run notes jobs
# ---------------------------------------------------------------------------


def _make_inprocess_search_fn(store):
    """In-process search function backed by SalienceRetriever (no MCP subprocess)."""
    from matchday.index.retriever import SalienceRetriever

    retriever = SalienceRetriever(store)

    async def search_fn(fixture_id: str, query: str, k: int) -> list[dict]:
        facts = retriever.search(fixture_id, query, k)
        return [f.model_dump(mode="json") for f in facts]

    return search_fn


async def _run_one(
    fixture_id: str,
    model: str,
    store,
    search_fn,
    runs_dir: Path,
    experiment: str,
) -> tuple[str, float]:
    """Run one notes job. Returns (run_id, elapsed_seconds)."""
    from matchday.agent.graph import run_notes

    t0 = time.monotonic()
    result = await run_notes(
        fixture_id=fixture_id,
        model_role=model,
        loop=False,
        store=store,
        search_fn=search_fn,
        runs_dir=runs_dir,
        experiment=experiment,
    )
    elapsed = time.monotonic() - t0
    run_id = result.get("run_id", "unknown")
    if result.get("error"):
        print(f"  [warn] {fixture_id}/{model}: {result['error']}", file=sys.stderr)
    return run_id, elapsed


def run_base_phase(
    fixtures: list[dict],
    yes_flag: bool,
    store,
    experiment: str = _DEFAULT_EXPERIMENT,
) -> list[str]:
    """Run all base jobs. Returns list of run_ids."""
    runs_dir = REPO / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    search_fn = _make_inprocess_search_fn(store)
    models = ["small", "large"]

    # Build job list: (fixture_id, model)
    jobs: list[tuple[str, str]] = [(fx["game_id"], model) for fx in fixtures for model in models]

    run_ids: list[str] = []

    print(
        f"\n[base] {len(jobs)} jobs ({len(fixtures)} fixtures x {len(models)} models)"
        f"  experiment={experiment!r}"
    )
    print("[base] timing first 2 runs...")

    timing_runs: list[float] = []
    for i, (fixture_id, model) in enumerate(jobs):
        print(f"  [{i + 1}/{len(jobs)}] fixture={fixture_id} model={model}", end="", flush=True)
        run_id, elapsed = asyncio.run(
            _run_one(fixture_id, model, store, search_fn, runs_dir, experiment)
        )
        run_ids.append(run_id)
        timing_runs.append(elapsed)
        print(f" -> {elapsed:.1f}s (run_id={run_id})")

        if i == 1:
            avg = sum(timing_runs) / len(timing_runs)
            remaining = len(jobs) - 2
            projected = avg * remaining
            print(
                f"\n[base] first 2 runs: {timing_runs[0]:.1f}s + {timing_runs[1]:.1f}s"
                f" = {sum(timing_runs):.1f}s total"
            )
            print(f"[base] avg per run: {avg:.1f}s")
            print(f"[base] projected for remaining {remaining} runs: {projected / 60:.1f} min")

            if not yes_flag:
                try:
                    answer = input("\nContinue with remaining runs? [y/N] ").strip().lower()
                except EOFError:
                    answer = "y"
                if answer not in ("y", "yes"):
                    print("[base] aborted by user")
                    return run_ids
            else:
                print("[base] --yes flag set, continuing...")

    print(f"\n[base] done. {len(run_ids)} runs written to {runs_dir / 'runs.jsonl'}")
    return run_ids


# ---------------------------------------------------------------------------
# Shared: load and re-verify base runs
# ---------------------------------------------------------------------------


def _load_base_runs(
    git_sha: str | None = None,
    experiment: str = _DEFAULT_EXPERIMENT,
) -> list[dict]:
    """Load base runs, filtered to dirty=False and a single git_sha.

    git_sha defaults to the current HEAD.  If no clean runs exist at that sha,
    the function exits with a clear error.  Pass --git-sha <sha> to override.

    After sha/dirty filtering, deduplicates to one run per (model, fixture_id).
    """
    if not RUNS_FILE.exists():
        sys.exit(f"[error] {RUNS_FILE} not found. Run phase=base first.")

    # Resolve target sha
    if git_sha is None:
        try:
            import subprocess

            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            git_sha = result.stdout.strip() or "unknown"
        except Exception:
            git_sha = "unknown"

    all_runs: list[dict] = []
    with RUNS_FILE.open() as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("experiment") == experiment:
                all_runs.append(r)

    if not all_runs:
        sys.exit(f"[error] no runs with experiment={experiment!r} found in {RUNS_FILE}.")

    # Filter: dirty=False only
    n_before = len(all_runs)
    clean_runs = [r for r in all_runs if not r.get("dirty", True)]
    if len(clean_runs) < n_before:
        print(
            f"[load] dropped {n_before - len(clean_runs)} dirty run(s) "
            f"(dirty=True); {len(clean_runs)} clean runs remain"
        )

    # Filter: target git_sha only
    sha_runs = [r for r in clean_runs if r.get("git_sha") == git_sha]
    other_shas = {r.get("git_sha") for r in clean_runs if r.get("git_sha") != git_sha}
    if other_shas:
        print(
            f"[load] dropped {len(clean_runs) - len(sha_runs)} run(s) from other "
            f"sha(s) {sorted(other_shas)}; keeping sha={git_sha!r}"
        )
    if not sha_runs:
        sys.exit(
            f"[error] no clean runs at git_sha={git_sha!r}. "
            f"Re-run base phase on a clean commit, or pass --git-sha <sha>."
        )

    # Deduplicate: keep latest run per (model, fixture_id)
    seen: dict[tuple[str, str], dict] = {}
    for r in sha_runs:
        key = (r["model"], r["fixture_id"])
        if key not in seen or r["created_at"] > seen[key]["created_at"]:
            seen[key] = r
    runs = list(seen.values())
    if len(runs) < len(sha_runs):
        print(
            f"[load] deduplicated {len(sha_runs)} -> {len(runs)} runs "
            f"(kept latest per model/fixture)"
        )
    print(
        f"[load] loaded {len(runs)} base runs"
        f"  experiment={experiment!r}  sha={git_sha!r}"
        f"  from {RUNS_FILE}"
    )
    return runs


def _rebuild_facts(fixture_id: str, store) -> dict[str, dict]:
    """Return {fact_id: fact_dict} for all facts of a fixture."""
    from matchday.data.asof import get_fixture
    from matchday.facts.engine import build_facts
    from matchday.verify.fixture_context import make_fixture_context_fact

    team_names = {r["team_id"]: r["team_name"] for r in store.teams.iter_rows(named=True)}
    fixture = get_fixture(store, fixture_id)
    facts = build_facts(store, fixture)
    f0 = make_fixture_context_fact(fixture, team_names)
    all_facts = [f0.model_dump(mode="json")] + [f.model_dump(mode="json") for f in facts]
    return {f["fact_id"]: f for f in all_facts}


def _get_fixture_dict(fixture_id: str, store) -> dict:
    from matchday.data.asof import get_fixture

    fx = get_fixture(store, fixture_id)
    return fx.model_dump(mode="json")


def _reverify_runs(
    base_runs: list[dict],
    store,
) -> tuple[list[dict], list[dict], dict[str, dict]]:
    """Re-verify all claims in base_runs with the current verifier.

    Returns (all_base_claims, verified_claims, run_by_id).
    all_base_claims entries: {run_id, model, fixture_id, claim, status, reason}
    """
    from matchday.verify.verifier import verify_claims

    facts_cache: dict[str, dict[str, dict]] = {}
    fixture_cache: dict[str, dict] = {}
    _rebuild_fallback_count = 0

    def get_facts_for_run(run: dict) -> dict[str, dict]:
        nonlocal _rebuild_fallback_count
        stored = run.get("retrieved_facts") or []
        if stored:
            return {f["fact_id"]: f for f in stored}
        _rebuild_fallback_count += 1
        fx_id = run["fixture_id"]
        if fx_id not in facts_cache:
            facts_cache[fx_id] = _rebuild_facts(fx_id, store)
        return facts_cache[fx_id]

    def get_fixture_d(fx_id: str) -> dict:
        if fx_id not in fixture_cache:
            fixture_cache[fx_id] = _get_fixture_dict(fx_id, store)
        return fixture_cache[fx_id]

    run_by_id = {r["run_id"]: r for r in base_runs}
    all_base_claims: list[dict] = []

    print("[verify] re-verifying all base claims with current verifier...")
    for run in base_runs:
        claims = run.get("claims", [])
        if not claims:
            continue
        fx_id = run["fixture_id"]
        facts_by_id = get_facts_for_run(run)
        fixture = get_fixture_d(fx_id)
        results = verify_claims(claims, list(facts_by_id.values()), fixture, store=store)
        result_map = {r.claim_id: r for r in results}
        for claim in claims:
            r = result_map.get(claim["claim_id"])
            status = r.status.value if r else "UNKNOWN"
            reason = r.reason if r else ""
            all_base_claims.append(
                {
                    "run_id": run["run_id"],
                    "model": run["model"],
                    "fixture_id": fx_id,
                    "claim": claim,
                    "status": status,
                    "reason": reason,
                }
            )

    if _rebuild_fallback_count:
        print(
            f"[verify] warning: {_rebuild_fallback_count} run(s) used _rebuild_facts "
            f"fallback (run records predate retrieved_facts field)"
        )

    total_claims = len(all_base_claims)
    n_verified = sum(1 for c in all_base_claims if c["status"] == "VERIFIED")
    n_failed = sum(1 for c in all_base_claims if c["status"] == "FAILED")
    n_uns = sum(1 for c in all_base_claims if c["status"] == "UNSUPPORTED")
    print(
        f"[verify] base pool: {total_claims} claims "
        f"(verified={n_verified}, failed={n_failed}, unsupported={n_uns})"
    )

    verified_claims = [c for c in all_base_claims if c["status"] == "VERIFIED"]
    return all_base_claims, verified_claims, run_by_id


# ---------------------------------------------------------------------------
# Mutate phase
# ---------------------------------------------------------------------------


def _apply_operator(
    op: str,
    claim: dict,
    cited_facts: list[dict],
    fixture: dict,
    store,
    rng: Random,
) -> tuple[dict | None, dict[str, Any]]:
    """Apply one operator. Returns (mutated_claim, metadata) or (None, {})."""
    if op == "NUMBER":
        mutated, collision = mutate_NUMBER(claim, cited_facts)
        return mutated, {"collision": collision}
    elif op == "NAME":
        mutated = mutate_NAME(claim, cited_facts, fixture, store, rng)
        return mutated, {}
    elif op == "CONTEXT":
        mutated = mutate_CONTEXT(claim)
        return mutated, {}
    elif op == "CITATION":
        mutated = mutate_CITATION(claim, rng)
        return mutated, {}
    elif op == "UNSUPPORTED":
        mutated = mutate_UNSUPPORTED(claim)
        return mutated, {}
    elif op == "TEAM_SWAP":
        mutated = mutate_TEAM_SWAP(claim, fixture, store)
        return mutated, {}
    elif op == "NUMBER_SWAP":
        mutated = mutate_NUMBER_SWAP(claim, cited_facts)
        return mutated, {}
    return None, {}


EXPECTED_ERROR: dict[str, str] = {
    "NUMBER": "NUMBER",
    "NAME": "NAME",
    "CONTEXT": "CONTEXT",
    "CITATION": "CITATION",
    "UNSUPPORTED": "UNSUPPORTED",
    "TEAM_SWAP": "NAME",
    "NUMBER_SWAP": "NUMBER",
}


def run_mutate_phase(
    store,
    git_sha: str | None = None,
    experiment: str = _DEFAULT_EXPERIMENT,
    out_suffix: str = "",
) -> None:
    from matchday.verify.verifier import verify_claims

    base_runs = _load_base_runs(git_sha, experiment=experiment)
    if not base_runs:
        sys.exit(f"[error] no base runs found with experiment={experiment!r}")

    all_base_claims, verified_claims, run_by_id = _reverify_runs(base_runs, store)

    n_verified = sum(1 for c in all_base_claims if c["status"] == "VERIFIED")

    # False-flag check: re-verify VERIFIED claims verbatim
    print("[mutate] false-flag check on verified claims...")
    n_false_flags = 0
    facts_cache_ff: dict[str, dict[str, dict]] = {}

    def get_facts_ff(run_id: str, fx_id: str) -> dict[str, dict]:
        run = run_by_id.get(run_id, {"fixture_id": fx_id})
        stored = run.get("retrieved_facts") or []
        if stored:
            return {f["fact_id"]: f for f in stored}
        if fx_id not in facts_cache_ff:
            facts_cache_ff[fx_id] = _rebuild_facts(fx_id, store)
        return facts_cache_ff[fx_id]

    fixture_cache_ff: dict[str, dict] = {}

    def get_fixture_ff(fx_id: str) -> dict:
        if fx_id not in fixture_cache_ff:
            fixture_cache_ff[fx_id] = _get_fixture_dict(fx_id, store)
        return fixture_cache_ff[fx_id]

    for entry in verified_claims:
        claim = entry["claim"]
        fx_id = entry["fixture_id"]
        facts_by_id = get_facts_ff(entry["run_id"], fx_id)
        fixture = get_fixture_ff(fx_id)
        results = verify_claims([claim], list(facts_by_id.values()), fixture, store=store)
        if results[0].status.value != "VERIFIED":
            n_false_flags += 1
    print(f"[mutate] false flags: {n_false_flags}/{n_verified}")

    rng = Random(SEED)

    # Apply operators
    OPERATORS = ["NUMBER", "NAME", "CONTEXT", "CITATION", "UNSUPPORTED", "TEAM_SWAP", "NUMBER_SWAP"]
    op_results: dict[str, dict[str, Any]] = {
        op: {
            "n_applied": 0,
            "caught": 0,
            "caught_typed": 0,
            "n_collisions": 0,
            "mutations": [],
        }
        for op in OPERATORS
    }

    rng.seed(SEED)  # re-seed for reproducibility

    facts_cache_op: dict[str, dict[str, dict]] = {}
    fixture_cache_op: dict[str, dict] = {}

    def get_facts_op(run_id: str, fx_id: str) -> dict[str, dict]:
        run = run_by_id.get(run_id, {"fixture_id": fx_id})
        stored = run.get("retrieved_facts") or []
        if stored:
            return {f["fact_id"]: f for f in stored}
        if fx_id not in facts_cache_op:
            facts_cache_op[fx_id] = _rebuild_facts(fx_id, store)
        return facts_cache_op[fx_id]

    def get_fixture_op(fx_id: str) -> dict:
        if fx_id not in fixture_cache_op:
            fixture_cache_op[fx_id] = _get_fixture_dict(fx_id, store)
        return fixture_cache_op[fx_id]

    print(
        f"[mutate] applying {len(OPERATORS)} operators to {len(verified_claims)} verified claims..."
    )
    for op in OPERATORS:
        expected_err = EXPECTED_ERROR[op]
        count = 0
        for entry in verified_claims:
            claim = entry["claim"]
            fx_id = entry["fixture_id"]
            facts_by_id = get_facts_op(entry["run_id"], fx_id)
            fixture = get_fixture_op(fx_id)
            cited = [facts_by_id[fid] for fid in claim.get("fact_ids", []) if fid in facts_by_id]

            mutated, meta = _apply_operator(op, claim, cited, fixture, store, rng)
            if mutated is None:
                continue

            # Re-verify mutated claim
            from matchday.verify.verifier import verify_claims

            results = verify_claims([mutated], list(facts_by_id.values()), fixture, store=store)
            result = results[0]
            caught = result.status.value != "VERIFIED"
            caught_typed = caught and expected_err in result.error_types

            op_results[op]["n_applied"] += 1
            if caught:
                op_results[op]["caught"] += 1
            if caught_typed:
                op_results[op]["caught_typed"] += 1
            if meta.get("collision"):
                op_results[op]["n_collisions"] += 1

            op_results[op]["mutations"].append(
                {
                    "fixture_id": fx_id,
                    "run_id": entry["run_id"],
                    "model": entry["model"],
                    "original_text": claim["text"],
                    "mutated_text": mutated["text"],
                    "caught": caught,
                    "caught_typed": caught_typed,
                    "error_types": list(result.error_types),
                    "reason": result.reason,
                }
            )
            count += 1

        n = op_results[op]["n_applied"]
        caught_n = op_results[op]["caught"]
        recall = caught_n / n if n > 0 else 0.0
        print(f"  {op}: n={n} caught={caught_n} recall={recall:.1%}")

    # Build summary
    bs = {
        "total_runs": len(base_runs),
        "total_claims": len(all_base_claims),
        "verified_claims": n_verified,
        "failed_claims": sum(1 for c in all_base_claims if c["status"] == "FAILED"),
        "unsupported_claims": sum(1 for c in all_base_claims if c["status"] == "UNSUPPORTED"),
    }
    summary: dict[str, Any] = {}
    for op in OPERATORS:
        r = op_results[op]
        n = r["n_applied"]
        summary[op] = {
            "n_applied": n,
            "caught": r["caught"],
            "caught_typed": r["caught_typed"],
            "recall": round(r["caught"] / n, 4) if n > 0 else 0.0,
            "typed_recall": round(r["caught_typed"] / n, 4) if n > 0 else 0.0,
        }
        if op == "NUMBER":
            summary[op]["n_collisions"] = r["n_collisions"]

    output = {
        "generated_at": __import__("datetime").datetime.utcnow().isoformat() + "Z",
        "experiment": experiment,
        "seed": SEED,
        "base_run_ids": [r["run_id"] for r in base_runs],
        "base_stats": bs,
        "determinism_check": {
            "nondeterministic_claims": n_false_flags,
            "rate": round(n_false_flags / n_verified, 4) if n_verified > 0 else 0.0,
        },
        "operators": summary,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    mutation_path = RESULTS_DIR / f"mutation{out_suffix}.json"
    mutation_path.write_text(json.dumps(output, indent=2))
    print(f"\n[mutate] wrote {mutation_path}")

    # Print mutation table
    print("\n--- Mutation recall table ---")
    print(f"{'Operator':<14} {'N':>6} {'Caught':>8} {'Recall':>8} {'TypedRecall':>12}")
    print("-" * 52)
    for op in OPERATORS:
        s = summary[op]
        col_note = f"  ({s['n_collisions']} collisions)" if op == "NUMBER" else ""
        print(
            f"{op:<14} {s['n_applied']:>6} {s['caught']:>8} "
            f"{s['recall']:>7.1%} {s['typed_recall']:>11.1%}{col_note}"
        )
    det = output["determinism_check"]
    nd = det["nondeterministic_claims"]
    rate = det["rate"]
    print(f"\nDeterminism check: {nd} non-deterministic / {n_verified} verified ({rate:.1%})")


# ---------------------------------------------------------------------------
# Review phase: write review CSVs only (no mutation operators)
# ---------------------------------------------------------------------------


def _write_review_csvs(
    all_base_claims: list[dict],
    verified_claims: list[dict],
    store,
    run_by_id: dict[str, dict] | None = None,
    sample_n: int = 30,
    sample_seed: int = SEED,
    out_suffix: str = "",
) -> None:
    """Write review_flagged{out_suffix}.csv and review_sample{out_suffix}.csv."""
    facts_cache: dict[str, dict[str, dict]] = {}

    def get_facts_for_entry(entry: dict) -> dict[str, dict]:
        """Use stored facts from run record when available; rebuild otherwise."""
        run_id = entry.get("run_id", "")
        run = (run_by_id or {}).get(run_id)
        if run:
            stored = run.get("retrieved_facts") or []
            if stored:
                return {f["fact_id"]: f for f in stored}
        fx_id = entry["fixture_id"]
        if fx_id not in facts_cache:
            facts_cache[fx_id] = _rebuild_facts(fx_id, store)
        return facts_cache[fx_id]

    def cited_texts(claim: dict, entry: dict) -> str:
        facts_by_id = get_facts_for_entry(entry)
        texts = [
            facts_by_id[fid]["text"] for fid in claim.get("fact_ids", []) if fid in facts_by_id
        ]
        return " | ".join(texts)

    COLS = [
        "run_id",
        "model",
        "fixture_id",
        "claim_id",
        "claim_text",
        "cited_fact_texts",
        "verifier_status",
        "reasons",
        "human_label",
    ]

    # Flagged: all FAILED or UNSUPPORTED
    flagged = [c for c in all_base_claims if c["status"] in ("FAILED", "UNSUPPORTED")]
    flagged_path = RESULTS_DIR / f"review_flagged{out_suffix}.csv"
    with flagged_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLS)
        writer.writeheader()
        for entry in flagged:
            claim = entry["claim"]
            writer.writerow(
                {
                    "run_id": entry["run_id"],
                    "model": entry["model"],
                    "fixture_id": entry["fixture_id"],
                    "claim_id": claim["claim_id"],
                    "claim_text": claim["text"],
                    "cited_fact_texts": cited_texts(claim, entry),
                    "verifier_status": entry["status"],
                    "reasons": entry["reason"],
                    "human_label": "",
                }
            )
    print(f"[review] wrote {flagged_path} ({len(flagged)} rows)")

    # Sample: N random VERIFIED claims
    rng_sample = Random(sample_seed)
    sample_size = min(sample_n, len(verified_claims))
    sampled = rng_sample.sample(verified_claims, sample_size)
    sample_path = RESULTS_DIR / f"review_sample{out_suffix}.csv"
    with sample_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLS)
        writer.writeheader()
        for entry in sampled:
            claim = entry["claim"]
            writer.writerow(
                {
                    "run_id": entry["run_id"],
                    "model": entry["model"],
                    "fixture_id": entry["fixture_id"],
                    "claim_id": claim["claim_id"],
                    "claim_text": claim["text"],
                    "cited_fact_texts": cited_texts(claim, entry),
                    "verifier_status": entry["status"],
                    "reasons": entry["reason"],
                    "human_label": "",
                }
            )
    print(f"[review] wrote {sample_path} ({sample_size} rows)")


def run_review_phase(
    store,
    git_sha: str | None = None,
    experiment: str = _DEFAULT_EXPERIMENT,
    sample_n: int = 30,
    sample_seed: int = SEED,
    out_suffix: str = "",
) -> None:
    """Re-verify base runs and write review CSVs (no mutation operators)."""
    base_runs = _load_base_runs(git_sha, experiment=experiment)
    if not base_runs:
        sys.exit(f"[error] no base runs found with experiment={experiment!r}")

    all_base_claims, verified_claims, run_by_id = _reverify_runs(base_runs, store)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    _write_review_csvs(
        all_base_claims,
        verified_claims,
        store,
        run_by_id,
        sample_n=sample_n,
        sample_seed=sample_seed,
        out_suffix=out_suffix,
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _load_fixtures(fixtures_file: Path) -> list[dict]:
    """Load fixture list from a JSON file.

    Accepts files with keys "eval", "heldout", or any other single key.
    For files with multiple keys, "eval" takes precedence, then "heldout".
    """
    data = json.loads(fixtures_file.read_text())
    for key in ("eval", "heldout"):
        if key in data:
            return data[key]
    # Fall back to the first key's value if it's a list
    for v in data.values():
        if isinstance(v, list):
            return v
    sys.exit(f"[error] no fixture list found in {fixtures_file}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Mutation eval (E3)")
    parser.add_argument(
        "--phase",
        choices=["base", "mutate", "review", "all"],
        default="all",
        help="Which phase to run (default: all)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip confirmation after timing runs (base phase)",
    )
    parser.add_argument(
        "--fixtures-file",
        default=None,
        metavar="PATH",
        help=(f"Path to fixtures JSON file (base phase only). Default: {_DEFAULT_FIXTURES_FILE}"),
    )
    parser.add_argument(
        "--experiment",
        default=_DEFAULT_EXPERIMENT,
        metavar="NAME",
        help=(
            "Experiment tag for base runs / filter for mutate+review"
            f" (default: {_DEFAULT_EXPERIMENT!r})"
        ),
    )
    parser.add_argument(
        "--sample-n",
        type=int,
        default=30,
        metavar="N",
        help="Number of VERIFIED claims to sample for review_sample CSV (review phase, default: 30)",  # noqa: E501
    )
    parser.add_argument(
        "--sample-seed",
        type=int,
        default=SEED,
        metavar="S",
        help=f"RNG seed for review CSV sampling (review phase, default: {SEED})",
    )
    parser.add_argument(
        "--out-suffix",
        default="",
        metavar="STR",
        help="Suffix appended to output file names, e.g. '_heldout' (default: '')",
    )
    parser.add_argument(
        "--git-sha",
        default=None,
        metavar="SHA",
        help=(
            "Only use base runs from this git sha (default: current HEAD). "
            "Useful when re-running the mutate/review phase after a code change."
        ),
    )
    args = parser.parse_args()

    from matchday.data.store import DataStore

    store = DataStore.from_parquet(REPO / "data")

    if args.phase in ("base", "all"):
        fixtures_file = Path(args.fixtures_file) if args.fixtures_file else _DEFAULT_FIXTURES_FILE
        fixtures = _load_fixtures(fixtures_file)
        run_base_phase(fixtures, args.yes, store, experiment=args.experiment)

    if args.phase in ("mutate", "all"):
        run_mutate_phase(
            store,
            git_sha=args.git_sha,
            experiment=args.experiment,
            out_suffix=args.out_suffix,
        )

    if args.phase == "review":
        run_review_phase(
            store,
            git_sha=args.git_sha,
            experiment=args.experiment,
            sample_n=args.sample_n,
            sample_seed=args.sample_seed,
            out_suffix=args.out_suffix,
        )


if __name__ == "__main__":
    main()
