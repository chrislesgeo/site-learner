"""Recording uploads and validation jobs (SPEC §5 job_offer / job_accept, §6.4 A).

    extension --recording--> hub --> JobBoard.on_recording: save (scrubbed) -> build
      fixture site: validate in a FixtureSession (bundled Chromium)
      real site:    job_offer to the builder's extension -> they click Accept ->
                    job_accept -> validation runs in their browser (RelayDriver)

Only devices that said `role: builder` in hello may upload recordings.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from brain.api.hub import Hub
from brain.config import Settings
from brain.drivers.direct import helper_names
from brain.drivers.relay import RelayDriver
from brain.exec.executor import Executor, SkillResult
from brain.exec.guard import ServerGuard
from brain.exec.pacing import Pacer
from brain.exec.verify import final_hazards
from brain.learn.generate import BuildResult, SkillBuilder, write_result
from brain.learn.recordings import RecordingRejected, RecordingStore
from brain.learn.session import FixtureSession, fixture_name, start_url_of
from brain.llm.client import LLMClient
from brain.skills.library import load_library
from brain.skills.schema import NavigateEvent, Recording, Site, Skill
from brain.skills.scrub import Scrubber

log = logging.getLogger(__name__)
ACCEPT_TIMEOUT_S = 3600.0


def site_dir_for(settings: Settings, domain: str) -> Path:
    """Where a site's site.json lives: sites/<domain>/, or fixtures/sites/<name>/ for fixtures."""
    name = fixture_name(domain)
    return settings.fixtures_dir / name if name else settings.sites_dir / domain


def output_dir_for(settings: Settings, domain: str) -> Path:
    """Where built skills go. Fixture builds go to runs/built/ so hand-written fixture skills stay as they are."""
    return settings.runs_dir / "built" / domain if fixture_name(domain) else settings.sites_dir / domain


@dataclass
class Job:
    job_id: str
    device_id: str
    skill_id: str
    site: str
    inputs: int
    accepted: asyncio.Event = field(default_factory=asyncio.Event)


class JobBoard:
    def __init__(self, hub: Hub, settings: Settings, *, llm: LLMClient | None = None,
                 fixtures_in_browser: bool = False) -> None:
        """fixtures_in_browser: validate fixture sites through the builder's browser too (tests the job flow)."""
        self.hub = hub
        self.settings = settings
        self.llm = llm
        self.scrubber = Scrubber.from_accounts(settings.accounts_dir)
        self.store = RecordingStore(settings.recordings_dir, self.scrubber)
        self.fixtures_in_browser = fixtures_in_browser
        self.jobs: dict[str, Job] = {}
        self.results: list[BuildResult] = []
        self.done = asyncio.Condition()
        self._session: FixtureSession | None = None
        self._session_site: str | None = None
        self._build_lock = asyncio.Lock()  # one build at a time: they share the validation browser
        hub.on_recording = self.on_recording
        hub.on_job_accept = self.on_job_accept

    # ---- hub hooks ------------------------------------------------------------------

    async def on_recording(self, device_id: str, raw: dict[str, Any]) -> None:
        conn = self.hub.connections.get(device_id)
        if not conn or not conn.hello or conn.hello.get("role") != "builder":
            log.warning("recording from %s refused: not a builder device", device_id)
            return
        try:
            rec = self.store.save(raw)
        except RecordingRejected as e:
            log.warning("recording refused: %s", e)
            return
        asyncio.get_running_loop().create_task(self._build_logged(device_id, rec))

    async def on_job_accept(self, device_id: str, job_ids: list[str]) -> None:
        for jid in job_ids:
            job = self.jobs.get(jid)
            if job and job.device_id == device_id:
                job.accepted.set()

    # ---- building -----------------------------------------------------------------------

    async def _build_logged(self, device_id: str, rec: Recording) -> None:
        try:
            async with self._build_lock:
                res = await self.build(device_id, rec)
        except Exception as e:  # noqa: BLE001 - one bad build mustn't stop the hub
            log.exception("build of %s failed", rec.recording_id)
            res = BuildResult(rec.name, "rejected", reasons=[f"error: {e}"])
        async with self.done:
            self.results.append(res)
            self.done.notify_all()

    async def wait_results(self, n: int, timeout_s: float) -> list[BuildResult]:
        async with self.done:
            await asyncio.wait_for(self.done.wait_for(lambda: len(self.results) >= n), timeout_s)
            return list(self.results)

    async def build(self, device_id: str, rec: Recording) -> BuildResult:
        site = load_library(site_dir_for(self.settings, rec.site)).site
        out = output_dir_for(self.settings, rec.site)
        if fixture_name(rec.site) and not self.fixtures_in_browser:
            session = await self._fixture_session(site)
            res = await SkillBuilder(site, session.runner(start_url_of(rec)), llm=self.llm,
                                     scrubber=self.scrubber).build(rec)
        else:
            res = await self._build_in_browser(device_id, rec, site)
        write_result(res, out, rec)
        return res

    async def _fixture_session(self, site: Site) -> FixtureSession:
        """One fixture browser per site for the hub's lifetime, like a builder's browser."""
        if self._session is None or self._session_site != site.domain:
            if self._session is not None:
                await self._session.__aexit__(None, None, None)
            self._session = await FixtureSession(self.settings, site).__aenter__()
            self._session_site = site.domain
        return self._session

    async def close(self) -> None:
        if self._session is not None:
            await self._session.__aexit__(None, None, None)
            self._session = None

    async def _build_in_browser(self, device_id: str, rec: Recording, site: Site) -> BuildResult:
        start = next(e.url for e in rec.events if isinstance(e, NavigateEvent))
        u = urlsplit(start)
        origin = f"{u.scheme}://{u.netloc}"
        job = Job(f"job_{uuid.uuid4().hex[:10]}", device_id, rec.name, rec.site, inputs=3)
        self.jobs[job.job_id] = job
        driver: RelayDriver | None = None
        pacer = Pacer(self.settings.politeness.for_site(site.politeness.overrides()))

        async def run(skill: Skill, params: dict[str, Any], use_fast_path: bool) -> SkillResult:
            nonlocal driver
            if driver is None:  # the first run waits for the builder to accept the job
                conn = await self.hub.connection(device_id)
                await conn.send({"type": "job_offer", "jobs": [{
                    "job_id": job.job_id, "site": rec.site, "skill": rec.name, "inputs": job.inputs,
                    "estimated_pages": 4 * job.inputs}]})
                await asyncio.wait_for(job.accepted.wait(), ACCEPT_TIMEOUT_S)
                driver = RelayDriver(self.hub, device_id=device_id, run_id=f"{job.job_id}-run", origin=origin,
                                     pacer=pacer, helpers=helper_names(self.settings.shared_dir))
                await driver.start(mode="validate", site_status=site.automation.status,
                                   title=f"Checking the new skill {rec.name}", hazards=final_hazards(site),
                                   politeness={"min_interval_s": pacer.rules.min_interval_s,
                                               "max_pages_per_run": pacer.rules.max_pages_per_run})
            pacer.pages = 0
            await driver.step(f"Trying {skill.id} with {len(params)} input(s)")
            await pacer.wait_slot()
            await driver.navigate(origin + start_url_of(rec))
            ex = Executor(driver, site=site, origin=origin, run_id=driver.run_id, guard=ServerGuard("validate"),
                          pacer=pacer, target_timeout_s=6.0, wait_timeout_s=12.0)
            return await ex.run(skill, params)

        try:
            return await SkillBuilder(site, run, llm=self.llm, scrubber=self.scrubber).build(rec)
        finally:
            if driver is not None:
                await driver.end("ok", f"checked {rec.name}")
