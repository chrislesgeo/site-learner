"""site-learner command line. Commands are stubs until their phase lands."""

from __future__ import annotations

import typer

from site_learner.config import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)


def _require_allowed(domain: str) -> None:
    if not Settings().allowlist.is_allowed(domain):
        typer.echo(f"{domain} is not in config/allowlist.yaml", err=True)
        raise typer.Exit(2)


def _not_yet(cmd: str, phase: int) -> None:
    typer.echo(f"{cmd}: not implemented yet (phase {phase})")
    raise typer.Exit(1)


@app.command()
def explore(
    domain: str,
    budget: int = typer.Option(40, help="Page budget for this run."),
) -> None:
    """Explore DOMAIN and learn skills (phase 4)."""
    _require_allowed(domain)
    _not_yet("explore", 4)


@app.command()
def validate(domain: str) -> None:
    """Re-run every skill for DOMAIN in validate mode (phase 5)."""
    _require_allowed(domain)
    _not_yet("validate", 5)


@app.command()
def report(domain: str) -> None:
    """Per-skill and per-site metrics for DOMAIN (phase 6)."""
    _not_yet("report", 6)


@app.command()
def login(domain: str) -> None:
    """Open a browser so a human can log in to a test account (phase 1+)."""
    _require_allowed(domain)
    _not_yet("login", 1)


@app.command()
def config() -> None:
    """Print the resolved config."""
    s = Settings()
    typer.echo(f"root:      {s.root}")
    typer.echo(f"allowlist: {', '.join(d.domain for d in s.allowlist.domains)}")
    for role, rc in s.models.roles.items():
        typer.echo(f"{role:9}  {rc.model}")


if __name__ == "__main__":
    app()
