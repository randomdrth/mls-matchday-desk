import asyncio
import zoneinfo
from pathlib import Path
from typing import Any, NoReturn

import polars as pl
import typer
from typer.core import TyperCommand

from matchday.config import settings
from matchday.data.asof import get_fixture
from matchday.data.store import DataStore
from matchday.facts.engine import build_facts

app = typer.Typer(help="MLS Matchday Desk CLI")
site_app = typer.Typer(help="Static demo site")
app.add_typer(site_app, name="site")

_NY = zoneinfo.ZoneInfo("America/New_York")


@app.command()
def facts(fixture_id: str) -> None:
    """Compute and print storyline facts for a fixture, sorted by salience."""
    try:
        store = DataStore.from_parquet(settings.data_dir)
    except Exception as exc:
        typer.echo(f"[error] failed to load data: {exc}", err=True)
        raise typer.Exit(1)
    try:
        fixture = get_fixture(store, fixture_id)
    except KeyError as exc:
        typer.echo(f"[error] {exc}", err=True)
        raise typer.Exit(1)

    # Fixture header with kickoff in America/New_York
    home_row = store.teams.filter(pl.col("team_id") == fixture.home_team_id)
    away_row = store.teams.filter(pl.col("team_id") == fixture.away_team_id)
    home_name = str(home_row["team_name"][0]) if not home_row.is_empty() else fixture.home_team_id
    away_name = str(away_row["team_name"][0]) if not away_row.is_empty() else fixture.away_team_id
    kickoff_ny = fixture.kickoff.astimezone(_NY)
    date_str = kickoff_ny.strftime("%-m/%-d/%Y %-I:%M %p ET")
    typer.echo(f"{home_name} vs {away_name} | {date_str}")
    typer.echo("-" * 60)

    fact_list = build_facts(store, fixture)
    if not fact_list:
        typer.echo("No facts generated.")
        return
    for f in fact_list:
        typer.echo(f"[{f.salience:.2f}] [{f.fact_type.value}] {f.text}")


@app.command()
def notes(
    fixture_id: str,
    model: str = typer.Option("small", help="Model size: small or large"),
    loop: bool | None = typer.Option(
        None,
        "--loop/--no-loop",
        help="Verify-revise loop on or off (default: LOOP_ENABLED)",
        show_default=False,
    ),
    no_review: bool = typer.Option(
        False, "--no-review", help="Finalize at once, without human review (for evals)"
    ),
    experiment: str | None = typer.Option(
        None, "--experiment", help="Tag the run record, e.g. demo (default: no tag)"
    ),
    seed: int | None = typer.Option(None, "--seed", help="Model seed (default: DEFAULT_SEED)"),
) -> None:
    """Draft pregame match notes for a fixture and stop for human review."""
    from matchday.agent.graph import run_notes

    loop = settings.loop_enabled if loop is None else loop
    typer.echo(f"[matchday] notes: fixture={fixture_id} model={model} loop={loop}")
    store = DataStore.from_parquet(settings.data_dir)
    review = not no_review

    result = asyncio.run(
        run_notes(
            fixture_id=fixture_id,
            review=review,
            model_role=model,
            loop=loop,
            store=store,
            runs_dir=settings.runs_dir,
            experiment=experiment,
            seed=seed,
        )
    )

    # Surface retrieval error (no facts found)
    if result.get("error"):
        typer.echo(f"\n[error] {result['error']}", err=True)
        raise typer.Exit(code=1)

    # Summary stats
    run_id = result.get("run_id", "?")
    timings = result.get("node_timings", {})
    total_latency = sum(timings.values())
    tokens = result.get("token_counts", [])
    total_in = sum(t.get("input_tokens", 0) for t in tokens)
    total_out = sum(t.get("output_tokens", 0) for t in tokens)
    parse_failures = result.get("parse_failures", 0)

    typer.echo(
        f"\n[run_id={run_id}] latency={total_latency:.1f}s "
        f"tokens_in={total_in} tokens_out={total_out} "
        f"parse_failures={parse_failures}"
    )

    if loop:
        revisions = result.get("revisions", [])
        dropped = [r for r in revisions if r["action"] == "drop"]
        last = result["round_counts"][-1]
        typer.echo(
            f"[revise] rounds={result['revise_count']} dropped={len(dropped)} "
            f"still_failing={last['failed'] + last['unsupported']}"
        )
        for r in dropped:
            typer.echo(f"[dropped] {r['claim_id']}: {r['before']['text']}")

    if review:
        _print_draft(result)
        typer.echo(f"\nrun_id={run_id} awaiting review")
    else:
        _print_final(result)


def _print_draft(state: dict[str, Any]) -> None:
    """Print each claim with its id and verification status."""
    results = {r["claim_id"]: r for r in state["verification"]}
    claims = state["draft"]["claims"]
    typer.echo("\n" + "=" * 70)
    for claim in claims:
        _print_claim(claim, results[claim["claim_id"]])
    if not claims:
        typer.echo("(no claims in the draft)")
    typer.echo("=" * 70)


def _print_claim(claim: dict[str, Any], result: dict[str, Any]) -> None:
    typer.echo(f"[{claim['claim_id']}] {result['status']} ({claim['section']}) {claim['text']}")
    if result["status"] != "VERIFIED":
        typer.echo(f"    {', '.join(result['error_types'])}: {result['reason']}")


def _print_final(state: dict[str, Any]) -> None:
    """Print a finalized run and save its Markdown. A rejected run has no notes."""
    run_id, outcome = state["run_id"], state["review"]["outcome"]
    if state["final_notes"]:
        typer.echo("\n" + "=" * 70)
        typer.echo(state["final_notes"])
        typer.echo("=" * 70)
        md_path = settings.runs_dir / f"{run_id}.md"
        md_path.write_text(state["final_notes"], encoding="utf-8")
        typer.echo(f"[saved] {md_path}")
    typer.echo(f"run_id={run_id} finalized ({outcome})")


class _ReviewCommand(TyperCommand):
    """Makes --edit take two values. Typer cannot declare a repeatable pair."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        next(p for p in self.params if p.name == "edit").nargs = 2


@app.command(cls=_ReviewCommand)
def review(
    run_id: str,
    approve: bool = typer.Option(False, "--approve", help="Approve the draft and finalize"),
    reject: bool = typer.Option(False, "--reject", help="Reject the draft and finalize"),
    edit: list[tuple] = typer.Option(
        [], "--edit", metavar="CLAIM_ID TEXT", help="Replace a claim's text (repeatable)"
    ),
    drop: list[str] = typer.Option(
        [], "--drop", metavar="CLAIM_ID", help="Remove a claim (repeatable)"
    ),
    interactive: bool = typer.Option(False, "--interactive", help="Prompt for each claim"),
    reviewer: str = typer.Option("unspecified", "--reviewer", help="Name saved with the feedback"),
) -> None:
    """Review a draft that is awaiting review.

    --edit and --drop without --approve save the change and leave the run awaiting review.
    Exit codes: 1 if the run cannot be reviewed, 2 if the flags are invalid.
    """
    from matchday.agent.graph import load_pending
    from matchday.agent.review import RunNotReviewableError

    if interactive and (approve or reject or edit or drop):
        _invalid_flags("--interactive cannot be combined with other actions")
    if approve and reject:
        _invalid_flags("--approve cannot be combined with --reject")
    if not reviewer.strip():
        _invalid_flags("--reviewer is blank")
    if not interactive:
        decision = "approve" if approve else "reject" if reject else None
        _submit_review(run_id, decision, edit, drop, reviewer)
        return

    try:
        state = asyncio.run(load_pending(run_id, settings.runs_dir))
    except RunNotReviewableError as exc:
        typer.echo(f"[error] {exc}", err=True)
        raise typer.Exit(1)
    edits, drops = _prompt_claims(state)
    if edits or drops:
        _submit_review(run_id, None, edits, drops, reviewer)
    answer = _ask("[a]pprove, [r]eject or [l]ater", "arl")
    if answer != "l":
        _submit_review(run_id, "approve" if answer == "a" else "reject", [], [], reviewer)


def _invalid_flags(message: str) -> NoReturn:
    typer.echo(f"[error] {message}", err=True)
    raise typer.Exit(2)


def _submit_review(
    run_id: str, decision: str | None, edits: list[tuple], drops: list[str], reviewer: str
) -> None:
    """Send one review to the graph and print the result. Exits on an invalid review."""
    from pydantic import ValidationError

    from matchday.agent.graph import review_run
    from matchday.agent.review import (
        ClaimEdit,
        InvalidReviewError,
        ReviewRequest,
        RunNotReviewableError,
    )

    try:
        request = ReviewRequest(
            decision=decision,
            edits=[ClaimEdit(claim_id=cid, text=text) for cid, text in edits],
            drops=drops,
            reviewer=reviewer,
        )
    except ValidationError as exc:
        _invalid_flags(exc.errors()[0]["msg"])
    try:
        store = DataStore.from_parquet(settings.data_dir)
    except Exception as exc:
        typer.echo(f"[error] failed to load data: {exc}", err=True)
        raise typer.Exit(1)
    try:
        state = asyncio.run(review_run(run_id, request, store, settings.runs_dir))
    except RunNotReviewableError as exc:
        typer.echo(f"[error] {exc}", err=True)
        raise typer.Exit(1)
    except InvalidReviewError as exc:
        _invalid_flags(str(exc))

    if state["review"]["outcome"] is None:
        _print_draft(state)
        typer.echo(f"\nrun_id={run_id} awaiting review")
        return
    for cid in state["review"]["overridden"]:
        typer.echo(f"[override] {cid} approved without passing verification")
    _print_final(state)


def _ask(question: str, choices: str) -> str:
    """Prompt until the answer is one of the choice letters."""
    while True:
        answer = typer.prompt(question).strip().lower()
        if answer and answer in choices:
            return answer


def _prompt_claims(state: dict[str, Any]) -> tuple[list[tuple[str, str]], list[str]]:
    """Ask what to do with each claim. Returns the edits and drops."""
    results = {r["claim_id"]: r for r in state["verification"]}
    fact_text = {f["fact_id"]: f["text"] for f in state["retrieved_facts"]}
    edits: list[tuple[str, str]] = []
    drops: list[str] = []
    for claim in state["draft"]["claims"]:
        cid = claim["claim_id"]
        typer.echo("")
        _print_claim(claim, results[cid])
        for fid in claim["fact_ids"]:
            typer.echo(f"    cites: {fact_text.get(fid, f'{fid} (not retrieved)')}")
        answer = _ask("[k]eep, [e]dit or [d]rop", "ked")
        if answer == "e":
            edits.append((cid, typer.prompt("New text")))
        elif answer == "d":
            drops.append(cid)
    return edits, drops


@app.command()
def verify(run_id: str) -> None:
    """Re-verify claims from a logged run and print a per-claim table."""
    import json

    from matchday.facts.engine import build_facts
    from matchday.verify.fixture_context import make_fixture_context_fact
    from matchday.verify.verifier import verify_claims

    runs_file = settings.runs_dir / "runs.jsonl"
    if not runs_file.exists():
        typer.echo("No runs found in runs/.", err=True)
        raise typer.Exit(1)

    run: dict | None = None
    with runs_file.open() as f:
        for line in f:
            r = json.loads(line)
            if r["run_id"] == run_id:
                run = r
                break

    if run is None:
        typer.echo(f"Run {run_id} not found.", err=True)
        raise typer.Exit(1)

    store = DataStore.from_parquet(settings.data_dir)
    team_names = {r["team_id"]: r["team_name"] for r in store.teams.iter_rows(named=True)}

    fixture = get_fixture(store, run["fixture_id"])
    facts = build_facts(store, fixture)
    f0 = make_fixture_context_fact(fixture, team_names)

    all_facts = [f0.model_dump(mode="json")] + [f.model_dump(mode="json") for f in facts]
    fixture_dict = fixture.model_dump(mode="json")

    results = verify_claims(run["claims"], all_facts, fixture_dict, store=store)

    home_name = team_names.get(fixture.home_team_id, fixture.home_team_id)
    away_name = team_names.get(fixture.away_team_id, fixture.away_team_id)

    typer.echo(f"\n{home_name} vs {away_name}")
    typer.echo(f"Run: {run_id}  |  Model: {run['model']}  |  Fixture: {run['fixture_id']}")
    typer.echo("=" * 90)
    typer.echo(f"{'Claim':<8} {'Status':<15} {'Errors':<35} Reason")
    typer.echo("-" * 90)
    for r in results:
        errors = ",".join(r.error_types) if r.error_types else "-"
        reason = r.reason[:34] if r.reason else "-"
        typer.echo(f"{r.claim_id:<8} {r.status:<15} {errors:<35} {reason}")
    typer.echo("=" * 90)

    n_ok = sum(1 for r in results if r.status.value == "VERIFIED")
    n_fail = sum(1 for r in results if r.status.value == "FAILED")
    n_uns = sum(1 for r in results if r.status.value == "UNSUPPORTED")
    typer.echo(f"Verified: {n_ok}  |  Failed: {n_fail}  |  Unsupported: {n_uns}")


@site_app.command("build")
def site_build(
    out: Path = typer.Option(None, "--out", help="Output folder (default: SITE_DIR, site/)"),
) -> None:
    """Build the static demo site from committed result files only. No model runs."""
    from matchday.site.build import build_site

    target = out or settings.site_dir
    try:
        pages = build_site(Path.cwd(), target)
    except (FileNotFoundError, FileExistsError, KeyError, ValueError) as e:
        typer.echo(f"[error] {e}", err=True)
        raise typer.Exit(1) from e
    typer.echo(f"Wrote {target.resolve()}")
    for p in pages:
        typer.echo(f"  {p.relative_to(target.resolve())}  {p.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    app()
