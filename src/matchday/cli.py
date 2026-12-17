import asyncio
import zoneinfo
from pathlib import Path

import polars as pl
import typer

from matchday.config import settings
from matchday.data.asof import get_fixture
from matchday.data.store import DataStore
from matchday.facts.engine import build_facts

app = typer.Typer(help="MLS Matchday Desk CLI")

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
) -> None:
    """Draft pregame match notes for a fixture."""
    from matchday.agent.graph import run_notes

    loop = settings.loop_enabled if loop is None else loop
    typer.echo(f"[matchday] notes: fixture={fixture_id} model={model} loop={loop}")
    store = DataStore.from_parquet(settings.data_dir)
    runs_dir = Path("runs")

    result = asyncio.run(
        run_notes(
            fixture_id=fixture_id,
            model_role=model,
            loop=loop,
            store=store,
            runs_dir=runs_dir,
        )
    )

    # Surface retrieval error (no facts found)
    if result.get("error"):
        typer.echo(f"\n[error] {result['error']}", err=True)
        raise typer.Exit(code=1)

    # Print notes
    typer.echo("\n" + "=" * 70)
    typer.echo(result.get("final_notes", "(no notes generated)"))
    typer.echo("=" * 70)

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

    # Save Markdown to runs/
    notes_text = result.get("final_notes", "")
    if notes_text:
        md_path = runs_dir / f"{run_id}.md"
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(notes_text, encoding="utf-8")
        typer.echo(f"[saved] {md_path}")


@app.command()
def review(run_id: str) -> None:
    """Resume a pending human-review interrupt for a run."""
    typer.echo(f"[error] review: run_id={run_id} (not implemented yet)", err=True)
    raise typer.Exit(1)


@app.command()
def verify(run_id: str) -> None:
    """Re-verify claims from a logged run and print a per-claim table."""
    import json

    from matchday.facts.engine import build_facts
    from matchday.verify.fixture_context import make_fixture_context_fact
    from matchday.verify.verifier import verify_claims

    runs_file = Path("runs") / "runs.jsonl"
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


if __name__ == "__main__":
    app()
