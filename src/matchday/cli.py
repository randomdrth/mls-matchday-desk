import typer

app = typer.Typer(help="MLS Matchday Desk CLI")


@app.command()
def facts(fixture_id: str) -> None:
    """Compute and print storyline facts for a fixture."""
    typer.echo(f"facts: fixture_id={fixture_id} (not implemented yet)")


@app.command()
def notes(
    fixture_id: str,
    model: str = typer.Option("small", help="Model size: small or large"),
    loop: bool = typer.Option(False, help="Enable verify-revise loop"),
) -> None:
    """Draft pregame match notes for a fixture."""
    typer.echo(f"notes: fixture_id={fixture_id} model={model} loop={loop} (not implemented yet)")


@app.command()
def review(run_id: str) -> None:
    """Resume a pending human-review interrupt for a run."""
    typer.echo(f"review: run_id={run_id} (not implemented yet)")


if __name__ == "__main__":
    app()
