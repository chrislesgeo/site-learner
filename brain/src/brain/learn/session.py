"""Validation runners: where a candidate skill gets run.

FixtureSession: one bundled-Chromium browser on a fixture site, kept for a
whole build session, the way a builder's own browser keeps its cookies (a
cart filled while validating add_to_cart is still there for go_to_checkout).
Pacing runs on a fake clock: fixture servers are local.

Real sites validate in a builder's browser through the extension (jobs.py).
"""

from __future__ import annotations

import uuid
from contextlib import AsyncExitStack
from typing import Any

from brain.config import Settings
from brain.drivers.direct import DirectCdpDriver
from brain.drivers.gate import RunGuardState
from brain.exec.executor import Executor, SkillResult
from brain.exec.guard import ServerGuard
from brain.exec.pacing import FakeClock, Pacer
from brain.exec.verify import final_hazards
from brain.fixtures.server import SITE_NAMES, serve_site
from brain.skills.schema import Recording, Site, Skill

FIXTURE_SUFFIX = ".fixture.test"


def fixture_name(domain: str) -> str | None:
    """shop.fixture.test -> shop; hover-menu.fixture.test -> hover_menu."""
    if not domain.endswith(FIXTURE_SUFFIX):
        return None
    name = domain[: -len(FIXTURE_SUFFIX)].replace("-", "_")
    return name if name in SITE_NAMES else None


class FixtureSession:
    def __init__(self, settings: Settings, site: Site) -> None:
        name = fixture_name(site.domain)
        if name is None:
            raise ValueError(f"{site.domain} is not a fixture site")
        self.settings = settings
        self.site = site
        self.name = name
        self._stack = AsyncExitStack()
        self.origin = ""
        self.driver: DirectCdpDriver | None = None
        self.pacer: Pacer | None = None
        self.runs = 0

    async def __aenter__(self) -> FixtureSession:
        fx = self._stack.enter_context(serve_site(self.name))
        self.origin = fx.url
        self.fixture = fx
        clock = FakeClock()
        self.pacer = Pacer(self.settings.politeness.for_site(self.site.politeness.overrides()),
                           clock=clock, sleep=clock.sleep)
        run = RunGuardState(f"validate-{uuid.uuid4().hex[:6]}", "validate", {fx.url}, self.pacer,
                            hazards=final_hazards(self.site))
        self.driver = await self._stack.enter_async_context(DirectCdpDriver.launch(
            run=run, allowlist=self.settings.relay_allowlist, bundle=self.settings.helpers_bundle,
            shared_dir=self.settings.shared_dir))
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self._stack.aclose()

    def runner(self, start_url: str):  # noqa: ANN201 - returns a validate.Runner
        """Run from `start_url` (relative), in validate mode, with a fresh page budget per run."""

        async def run(skill: Skill, params: dict[str, Any], use_fast_path: bool) -> SkillResult:
            assert self.driver is not None and self.pacer is not None
            self.runs += 1
            self.pacer.pages = 0
            self.driver.paused = None
            await self.pacer.wait_slot()
            await self.driver.navigate(self.origin + start_url)
            ex = Executor(self.driver, site=self.site, origin=self.origin, run_id=self.driver.run.run_id,
                          guard=ServerGuard("validate"), pacer=self.pacer, target_timeout_s=4.0, wait_timeout_s=8.0)
            return await ex.run(skill, params)

        return run


def start_url_of(rec: Recording) -> str:
    from brain.learn.compile import relative
    from brain.skills.schema import NavigateEvent

    return relative(next(e.url for e in rec.events if isinstance(e, NavigateEvent)))
