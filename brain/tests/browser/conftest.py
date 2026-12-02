"""Chromium tests: DirectCdpDriver + executor against the local fixture sites.

Offline: Playwright's bundled Chromium with a fresh temporary profile, and
the fixture servers on 127.0.0.1. Pacing runs on a fake clock, so the 2 s
gaps are checked without waiting for them.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from brain.config import Settings
from brain.drivers.direct import DirectCdpDriver
from brain.drivers.gate import RunGuardState
from brain.exec.executor import Executor, SkillResult
from brain.exec.guard import Approver, ServerGuard
from brain.exec.pacing import FakeClock, Pacer
from brain.exec.verify import final_hazards
from brain.fixtures.server import FixtureSite
from brain.skills.library import SiteLibrary, load_library
from brain.skills.schema import Site, Skill

ROOT = Path(__file__).resolve().parents[3]
HELPERS_DIR = ROOT / "shared" / "page-helpers"


def _stale(bundle: Path) -> bool:
    if not bundle.is_file():
        return True
    sources = [*(HELPERS_DIR / "src").rglob("*.ts"), HELPERS_DIR / "package.json", HELPERS_DIR / "vite.config.ts"]
    return any(s.stat().st_mtime > bundle.stat().st_mtime for s in sources)


@pytest.fixture(scope="session")
def helpers_bundle(settings: Settings) -> Path:
    """The page-helper bundle, rebuilt with pnpm when its sources are newer."""
    bundle = settings.helpers_bundle
    if _stale(bundle):
        pnpm = shutil.which("pnpm")
        if pnpm is None:
            pytest.fail("page helpers need building and pnpm is not installed: run `pnpm -r build`")
        subprocess.run([pnpm, "-C", str(HELPERS_DIR), "build"], check=True, cwd=ROOT,
                       env={**os.environ, "CI": "1"}, capture_output=True)
    return bundle


@dataclass
class Harness:
    fixture: FixtureSite
    lib: SiteLibrary
    driver: DirectCdpDriver
    executor: Executor
    pacer: Pacer
    clock: FakeClock | None
    run: RunGuardState | None  # the brain-side relay gate (direct driver only)
    kind: str = "direct"
    agent_page: Any = None  # Playwright page of the agent tab (to act as the site or the user)

    @property
    def page(self) -> Any:
        return self.agent_page if self.agent_page is not None else self.driver._page_for_tests  # type: ignore[attr-defined]

    @property
    def run_id(self) -> str:
        return self.executor.run_id

    @property
    def url(self) -> str:
        return self.fixture.url

    @property
    def state(self):
        return self.fixture.state

    async def goto(self, path: str = "/") -> None:
        await self.pacer.wait_slot()
        await self.driver.navigate(self.fixture.url + path)

    async def skill(self, skill: str | Skill, params: dict[str, Any] | None = None) -> SkillResult:
        s = self.lib.skill(skill) if isinstance(skill, str) else skill
        return await self.executor.run(s, params or {})

    def gaps(self) -> list[float]:
        t = self.pacer.navigation_times
        return [b - a for a, b in zip(t, t[1:], strict=False)]


def minimal_site(domain: str, page_types: dict[str, Any], hazards: list[dict] | None = None) -> Site:
    return Site.model_validate({
        "domain": domain,
        "automation": {"status": "allowed", "checked": "2026-12-02", "note": "fixture"},
        "cloud_ok": False, "page_types": page_types, "logged_in_marker": [], "hazards": hazards or [],
        "challenge_markers": [], "politeness": {}, "stats": {"runs": 0, "challenges": 0, "handoffs": 0},
    })


def make_skill(site: str, steps: list[dict], post: dict, **extra: Any) -> Skill:
    return Skill.model_validate({
        "id": extra.pop("id", "test_skill"), "site": site, "version": 1, "status": "candidate", "kind": "navigate",
        "description": "test", "params": extra.pop("params", {}), "pre": extra.pop("pre", {"page_types": []}),
        "steps": steps, "post": post, "final": False, "hosts": ["extension"], "source": {"kind": "hand_written"},
        "stats": {"runs": 0, "fails": 0, "steps_total": 0, "agentic_steps": 0, "last_ok": None}, "usage_log": [],
        **extra,
    })


@pytest.fixture
async def open_site(
    settings: Settings, helpers_bundle: Path, fixture_site: Callable[[str], FixtureSite]
) -> AsyncIterator[Callable[..., Any]]:
    """`h = await open_site("shop")`: fixture server + Chromium + executor for that site.

    (tests/e2e/conftest.py provides the same fixture through the real extension.)

    library: which fixtures/sites/<name> to load skills from (drift uses "shop"),
             or a Site object for sites without one.
    mode:    the relay's mode; guard_mode / approver: the brain guard's (they
             differ only in tests that play a compromised brain).
    """
    async with AsyncExitStack() as stack:

        async def _open(name: str, *, library: str | Site | None = None, mode: str = "validate",
                        guard_mode: str | None = None, approver: Approver | None = None,
                        politeness: dict[str, Any] | None = None, user: str | None = None) -> Harness:
            fx = fixture_site(name)
            if isinstance(library, Site):
                lib = SiteLibrary(ROOT, library, {})
            else:
                lib = load_library(settings.fixtures_dir / (library or name))
            clock = FakeClock()
            rules = settings.politeness.for_site({**lib.site.politeness.overrides(), **(politeness or {})})
            pacer = Pacer(rules, clock=clock, sleep=clock.sleep)
            run = RunGuardState(f"run-{name}", mode, {fx.url}, pacer, hazards=final_hazards(lib.site))  # type: ignore[arg-type]
            driver = await stack.enter_async_context(DirectCdpDriver.launch(
                run=run, allowlist=settings.relay_allowlist, bundle=helpers_bundle, shared_dir=settings.shared_dir))
            if user is not None:  # the brain says yes; the user clicks Approve only if user == "approves"
                def approver(decision: Any, fp: Any, run: RunGuardState = run) -> bool:
                    if user == "approves":
                        run.approvals.grant(fp)  # stands in for the side panel click
                    return True
            guard = ServerGuard(guard_mode or mode, approver)  # type: ignore[arg-type]
            ex = Executor(driver, site=lib.site, origin=fx.url, run_id=run.run_id, guard=guard, pacer=pacer,
                          target_timeout_s=3.0, wait_timeout_s=6.0)
            return Harness(fx, lib, driver, ex, pacer, clock, run)

        yield _open
