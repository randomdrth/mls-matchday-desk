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
    store = DataStore.from_parquet(settings.data_dir)
    fixture = get_fixture(store, fixture_id)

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
    loop: bool = typer.Option(False, help="Enable verify-revise loop"),
) -> None:
    """Draft pregame match notes for a fixture."""
    from matchday.agent.graph import run_notes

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
    typer.echo(f"review: run_id={run_id} (not implemented yet)")


if __name__ == "__main__":
    app()
