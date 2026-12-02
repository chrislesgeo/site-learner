"""brain command line. Commands land phase by phase (docs/SPEC.md §9)."""

from __future__ import annotations

import threading
from contextlib import ExitStack
from pathlib import Path

import typer

from brain.config import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
fixtures_app = typer.Typer(no_args_is_help=True, help="Local fixture sites (fixtures/sites/).")
app.add_typer(fixtures_app, name="fixtures")


def _not_yet(cmd: str, phase: int) -> None:
    typer.echo(f"{cmd}: not implemented yet (phase {phase})")
    raise typer.Exit(1)


@app.command()
def serve(
    dev: bool = typer.Option(False, "--dev", help="Development mode: pairing codes printed here."),
    host: str = typer.Option("127.0.0.1", help="Address to listen on."),
    port: int = typer.Option(8787, help="Port for HTTP (/pair) and the WebSocket hub (/ws)."),
    llm: bool = typer.Option(False, "--llm", help="Let the builder model refine uploaded recordings (uses the API)."),
) -> None:
    """Run the WebSocket hub the extension connects to."""
    if not dev:
        typer.echo("serve: only --dev is supported for now (pairing by sign-in comes with deployment)")
        raise typer.Exit(1)
    import asyncio

    import uvicorn

    from brain.api.devices import CODE_TTL_S, DeviceStore
    from brain.api.hub import Hub
    from brain.config import project_root

    from brain.learn.jobs import JobBoard

    hub = Hub(DeviceStore(project_root() / "state" / "devices.json"))
    model = _llm(llm)

    async def main() -> None:
        board = JobBoard(hub, Settings(), llm=model)  # recordings in, skills out
        server = uvicorn.Server(uvicorn.Config(hub.app, host=host, port=port, log_level="info"))
        task = asyncio.create_task(server.serve())
        while not task.done():
            typer.echo(f"pairing code (valid {CODE_TTL_S // 60} min): {hub.devices.new_code()}")
            await asyncio.wait({task}, timeout=CODE_TTL_S)
        await board.close()

    asyncio.run(main())


def _llm(use: bool):  # noqa: ANN202
    """The builder model, only when asked for (--llm) and a key is in .env."""
    if not use:
        return None
    import os

    s = Settings()
    s.load_env()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        typer.echo("--llm needs ANTHROPIC_API_KEY in .env (not exported in the shell; see CLAUDE.md)")
        raise typer.Exit(1)
    from brain.llm.client import AnthropicClient

    return AnthropicClient(s.models)


@app.command("build-skill")
def build_skill(
    recording_id: str,
    llm: bool = typer.Option(False, "--llm", help="Let the builder model refine and repair (uses the API)."),
) -> None:
    """Recording -> validated skill. Fixture sites validate here; real sites through `serve --dev` jobs."""
    import asyncio

    from brain.learn.generate import SkillBuilder, write_result
    from brain.learn.jobs import output_dir_for, site_dir_for
    from brain.learn.recordings import RecordingStore
    from brain.learn.session import FixtureSession, fixture_name, start_url_of
    from brain.skills.library import load_library
    from brain.skills.scrub import Scrubber

    s = Settings()
    rec = RecordingStore(s.recordings_dir).load(recording_id)
    if not fixture_name(rec.site):
        typer.echo(f"{rec.site} is a real site: its skills validate in a builder's browser. Run "
                   "`brain serve --dev`, upload the recording from the side panel, and accept the job there.")
        raise typer.Exit(1)
    site = load_library(site_dir_for(s, rec.site)).site
    model = _llm(llm)

    async def main() -> None:
        async with FixtureSession(s, site) as session:
            res = await SkillBuilder(site, session.runner(start_url_of(rec)), llm=model,
                                     scrubber=Scrubber.from_accounts(s.accounts_dir)).build(rec)
        path = write_result(res, output_dir_for(s, rec.site), rec)
        typer.echo(f"{res.skill_id}: {res.status} after {res.attempts} attempt(s) -> {path}")
        for r in res.reasons:
            typer.echo(f"  {r}")
        if model is not None:
            typer.echo(f"model cost: ${model.meter.total_cost():.4f}")

    asyncio.run(main())


@app.command("import-devtools")
def import_devtools(
    file: Path,
    site: str = typer.Option(..., help="The site's domain, e.g. shop.fixture.test"),
    name: str = typer.Option(..., help="Skill id, e.g. search_products"),
    param: list[str] = typer.Option([], help="VALUE=NAME: a typed value that is a parameter"),
) -> None:
    """Chrome DevTools Recorder export -> recordings/<id>.json (then `brain build-skill <id>`)."""
    import json

    from brain.learn.devtools_import import ImportError_, from_devtools
    from brain.learn.recordings import RecordingStore
    from brain.skills.schema import dump
    from brain.skills.scrub import Scrubber

    params = dict(p.rsplit("=", 1) for p in param)
    s = Settings()
    try:
        rec = from_devtools(json.loads(file.read_text(encoding="utf-8")), site=site, name=name, params=params)
    except ImportError_ as e:
        typer.echo(f"import refused: {e}")
        raise typer.Exit(1) from None
    saved = RecordingStore(s.recordings_dir, Scrubber.from_accounts(s.accounts_dir)).save(dump(rec))
    typer.echo(f"saved {saved.recording_id}: now run `brain build-skill {saved.recording_id}`")


@app.command("purge-recordings")
def purge_recordings() -> None:
    """Delete recordings older than config/retention.yaml recordings_days."""
    from brain.learn.recordings import RecordingStore

    s = Settings()
    gone = RecordingStore(s.recordings_dir).purge(s.retention.recordings_days)
    typer.echo(f"deleted {len(gone)} recording(s) older than {s.retention.recordings_days} days")


@app.command()
def validate(domain: str) -> None:
    """Re-validate a site's skills (phase 5, with repair)."""
    _not_yet("validate", 5)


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
    typer.echo(f"retention:  raw runs {s.retention.raw_runs_days} days, recordings {s.retention.recordings_days} days")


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
