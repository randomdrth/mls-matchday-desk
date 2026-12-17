"""Run one chunk of the main experiment (E4): one condition, one repeat, 20 notes.

Usage (from the repo root, one at a time):
  uv run python evals/run_experiment.py --tag e4_small_loopoff_s42
  uv run python evals/run_experiment.py --status

Writes only to runs/. Finished fixtures are skipped, so a stopped chunk can be
started again with the same command. Every run must use the same clean commit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from evals import e4
from matchday.agent.graph import run_notes
from matchday.agent.llm import get_chat_model, model_tag
from matchday.config import settings
from matchday.data.store import DataStore
from matchday.tracking.runlog import run_provenance

REPO = Path(__file__).parent.parent


def load_runs(runs_dir: Path) -> list[dict[str, Any]]:
    """The E4 runs logged so far."""
    path = runs_dir / "runs.jsonl"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return e4.select([json.loads(line) for line in f if line.strip()])


def check_code(runs: list[dict[str, Any]]) -> None:
    """Exit unless the tree is clean and at the commit the earlier E4 runs used."""
    now = run_provenance()
    if now["dirty"]:
        sys.exit("[error] uncommitted changes. E4 runs need a clean tree (see git status).")
    other = {r["git_sha"] for r in runs} - {now["git_sha"]}
    if other:
        sys.exit(f"[error] HEAD is {now['git_sha']}, but earlier E4 runs used {sorted(other)}.")


def _ollama(path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(settings.ollama_base_url + path, data=data)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def prepare_model(role: str, seed: int) -> None:
    """Unload the other model, then load this one so no run includes the load time."""
    other = model_tag("large" if role == "small" else "small")
    if other in {m["name"] for m in _ollama("/api/ps")["models"]}:
        print(f"[e4] unloading {other}")
        _ollama("/api/generate", {"model": other, "keep_alive": 0})
        while other in {m["name"] for m in _ollama("/api/ps")["models"]}:
            time.sleep(1)
    print(f"[e4] loading {model_tag(role)}", flush=True)
    get_chat_model(role, seed=seed).invoke("Reply with OK.")


def run_chunk(tag: str, store: Any, runs_dir: Path, search_fn: Any = None) -> None:
    """Run every unfinished fixture for one tag. Exits with an error if a run fails."""
    condition = e4.CONDITIONS[tag]
    fixture_ids = e4.load_fixture_ids()
    done = {r["fixture_id"] for r in load_runs(runs_dir) if r["experiment"] == tag}
    todo = [fid for fid in fixture_ids if fid not in done]
    print(f"[e4] {tag}: {len(done)} done, {len(todo)} to run", flush=True)

    start = time.monotonic()
    for i, fixture_id in enumerate(todo, start=1):
        runs = load_runs(runs_dir)
        check_code(runs)
        problems = e4.find_problems(runs, fixture_ids)
        if problems:
            sys.exit("[error] " + "\n[error] ".join(problems))
        result = asyncio.run(
            run_notes(
                fixture_id,
                review=False,
                model_role=condition.model,
                loop=condition.loop,
                seed=condition.seed,
                store=store,
                search_fn=search_fn,
                runs_dir=runs_dir,
                experiment=tag,
            )
        )
        if result.get("error"):
            sys.exit(f"[error] {fixture_id}: {result['error']}")
        elapsed = time.monotonic() - start
        print(f"[e4] {tag} {i}/{len(todo)} {fixture_id} done, {elapsed:.0f}s so far", flush=True)
        if i == 2 and len(todo) > 2:
            left = elapsed / 2 * (len(todo) - 2) / 60
            print(f"[e4] projected time left in this chunk: {left:.1f} min", flush=True)
    print(f"[e4] {tag} complete")


def print_status(runs_dir: Path) -> None:
    counts = Counter(r["experiment"] for r in load_runs(runs_dir))
    total = len(e4.load_fixture_ids())
    for tag in e4.CONDITIONS:
        print(f"{tag:<24} {counts[tag]:>2}/{total}")
    print(f"{'total':<24} {sum(counts.values())}/{total * len(e4.CONDITIONS)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one E4 chunk")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--tag", choices=list(e4.CONDITIONS))
    group.add_argument("--status", action="store_true", help="Show finished runs per tag")
    args = parser.parse_args()
    if Path.cwd() != REPO.resolve():
        sys.exit(f"[error] run this from {REPO.resolve()}, so that .env is read")
    runs_dir = settings.runs_dir
    if args.status:
        print_status(runs_dir)
        return
    check_code(load_runs(runs_dir))
    condition = e4.CONDITIONS[args.tag]
    prepare_model(condition.model, condition.seed)
    run_chunk(args.tag, DataStore.from_parquet(settings.data_dir), runs_dir)


if __name__ == "__main__":
    main()
