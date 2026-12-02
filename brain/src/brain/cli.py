"""brain command line. Commands land phase by phase (docs/SPEC.md §9)."""

from __future__ import annotations

import threading
from contextlib import ExitStack

import typer

from brain.config import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
fixtures_app = typer.Typer(no_args_is_help=True, help="Local fixture sites (fixtures/sites/).")
app.add_typer(fixtures_app, name="fixtures")


def _not_yet(cmd: str, phase: int) -> None:
    typer.echo(f"{cmd}: not implemented yet (phase {phase})")
    raise typer.Exit(1)


@app.command()
def serve(dev: bool = typer.Option(False, "--dev", help="Development mode.")) -> None:
    """Run the WebSocket hub on :8787 (phase 2)."""
    _not_yet("serve", 2)


@app.command("build-skill")
def build_skill(recording_id: str) -> None:
    """Turn a recording into a candidate skill (phase 3)."""
    _not_yet("build-skill", 3)


@app.command()
def validate(domain: str) -> None:
    """Queue validation jobs for a site's skills (phase 3)."""
    _not_yet("validate", 3)


@app.command()
def report(domain: str) -> None:
    """Per-skill and per-site metrics (phase 5)."""
    _not_yet("report", 5)


@app.command()
def config() -> None:
    """Print the resolved config."""
    s = Settings()
    typer.echo(f"root:       {s.root}")
    for role, rc in s.models.roles.items():
        typer.echo(f"{role:10}  {rc.model}")
    p = s.politeness.defaults
    typer.echo(f"politeness: {p.min_interval_s}s between navigations, {p.max_pages_per_run} pages/run")
    typer.echo(f"retention:  raw runs {s.retention.raw_runs_days} days")


@fixtures_app.command("serve")
def fixtures_serve(
    site: list[str] = typer.Option([], "--site", help="Only these sites (repeatable). Default: all."),
) -> None:
    """Serve the fixture sites on fixed ports from 8700 until Ctrl+C."""
    from brain.fixtures.server import FIXED_PORTS, SITE_NAMES, serve_site

    names = site or list(SITE_NAMES)
    unknown = [n for n in names if n not in SITE_NAMES]
    if unknown:
        typer.echo(f"unknown fixture site(s): {', '.join(unknown)}", err=True)
        raise typer.Exit(2)
    with ExitStack() as stack:
        for name in names:
            fs = stack.enter_context(serve_site(name, port=FIXED_PORTS[name]))
            extra = f"  (other origin {fs.other_url})" if fs.other_url else ""
            typer.echo(f"{name:11} {fs.url}{extra}")
        typer.echo("Ctrl+C to stop")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    app()
