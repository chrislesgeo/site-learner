"""End-to-end: the real extension (extension/dist-test) in bundled Chromium.

Per test: a brain hub on 127.0.0.1:8797, a fresh temporary profile with the
extension loaded, pairing through the real side panel, then runs through
RelayDriver. Offline: fixture sites on 127.0.0.1 only. The test build is the
shipping build plus `host_permissions: ["http://127.0.0.1/*"]` (the fixtures)
and the test hub's address.

The user's clicks (Pair, Approve, STOP) are real clicks on the side panel page.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from playwright.async_api import BrowserContext, Page, async_playwright

from brain.api.devices import DeviceStore
from brain.api.hub import Hub
from brain.config import Settings
from brain.drivers.direct import helper_names
from brain.drivers.relay import RelayDriver
from brain.exec.executor import Executor
from brain.exec.guard import Approver, ServerGuard
from brain.exec.pacing import Pacer
from brain.exec.verify import final_hazards
from brain.fixtures.server import FixtureSite
from brain.skills.library import SiteLibrary, load_library
from brain.skills.schema import Site

from ..browser.conftest import Harness

ROOT = Path(__file__).resolve().parents[3]
EXT_DIR = ROOT / "extension"
DIST = EXT_DIR / "dist-test"
HUB_PORT = 8797  # baked into the test build (extension/vite.config.ts)


def _stale() -> bool:
    built = DIST / "manifest.json"
    if not built.is_file() or not (DIST / "page-helpers.js").is_file():
        return True
    sources = [*(EXT_DIR / "src").rglob("*.ts"), EXT_DIR / "manifest.json", EXT_DIR / "vite.config.ts",
               EXT_DIR / "sidepanel.html", *(ROOT / "shared").glob("*.json"),
               *(ROOT / "shared" / "page-helpers" / "src").rglob("*.ts")]
    return any(s.stat().st_mtime > built.stat().st_mtime for s in sources)


@pytest.fixture(scope="session")
def extension_dist() -> Path:
    if _stale():
        pnpm = shutil.which("pnpm")
        if pnpm is None:
            pytest.fail("the extension needs building and pnpm is not installed: run `pnpm -r build`")
        subprocess.run([pnpm, "-r", "build"], check=True, cwd=ROOT, env={**os.environ, "CI": "1"},
                       capture_output=True)
    return DIST


@pytest.fixture
async def hub() -> AsyncIterator[Hub]:
    h = Hub(DeviceStore())
    server = uvicorn.Server(uvicorn.Config(h.app, host="127.0.0.1", port=HUB_PORT, log_level="warning",
                                           lifespan="off", timeout_graceful_shutdown=1))
    task = asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started or task.done():
            break
        await asyncio.sleep(0.05)
    if task.done():
        task.result()  # e.g. port in use: raise it
    try:
        yield h
    finally:
        server.should_exit = True
        await task


@dataclass
class BrowserEnv:
    context: BrowserContext
    extension_id: str
    panel: Page  # the side panel page, opened in a tab so tests can click in it
    device_id: str

    async def agent_page(self, before: list[Page], timeout_s: float = 5.0) -> Page:
        """The agent tab the extension opened: the page that wasn't there `before` run_start."""
        for _ in range(int(timeout_s / 0.05)):
            pages = [p for p in self.context.pages if p not in before and not p.url.startswith("chrome-extension://")]
            if pages:
                return pages[-1]
            await asyncio.sleep(0.05)
        raise TimeoutError("no agent tab")


async def open_panel(context: BrowserContext, extension_id: str) -> Page:
    panel = await context.new_page()
    await panel.goto(f"chrome-extension://{extension_id}/sidepanel.html")
    return panel


async def pair(panel: Page, hub: Hub) -> str:
    await panel.fill("#code", hub.devices.new_code())
    await panel.click("#pair-form button")
    conn = await hub.connection(timeout_s=15)
    return conn.device_id


@pytest.fixture
async def browser(hub: Hub, extension_dist: Path, tmp_path: Path) -> AsyncIterator[BrowserEnv]:
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            str(tmp_path / "profile"), channel="chromium", headless=True, no_viewport=True,
            args=[f"--disable-extensions-except={extension_dist}", f"--load-extension={extension_dist}",
                  "--window-size=1280,900"])
        # Keep JS dialogs open for "the user" (Playwright would auto-dismiss them).
        context.on("page", lambda p: p.on("dialog", lambda d: None))
        try:
            sw = context.service_workers[0] if context.service_workers else \
                await context.wait_for_event("serviceworker", timeout=15000)
            ext_id = sw.url.split("/")[2]
            panel = await open_panel(context, ext_id)
            device_id = await pair(panel, hub)
            yield BrowserEnv(context, ext_id, panel, device_id)
        finally:
            await context.close()


def ui_approver(driver: RelayDriver, panel: Page) -> Approver:
    """The brain asks; the user clicks Approve in the side panel."""

    async def approve(decision: Any, fp: Any) -> bool:
        async def click() -> None:
            await panel.click("[data-testid=approve]", timeout=10000)

        clicking = asyncio.create_task(click())
        ok = await driver.request_approval(fp, f"{decision.label} on {fp.path}")
        await clicking
        return ok

    return approve


@pytest.fixture
async def open_site(settings: Settings, browser: BrowserEnv, hub: Hub,
                    fixture_site: Callable[[str], FixtureSite]) -> AsyncIterator[Callable[..., Any]]:
    """Same as tests/browser's open_site, but through the extension (RelayDriver)."""
    started: list[RelayDriver] = []

    async def _open(name: str, *, library: str | Site | None = None, mode: str = "validate",
                    guard_mode: str | None = None, approver: Approver | None = None,
                    politeness: dict[str, Any] | None = None, user: str | None = None) -> Harness:
        fx = fixture_site(name)
        lib = SiteLibrary(ROOT, library, {}) if isinstance(library, Site) else \
            load_library(settings.fixtures_dir / (library or name))
        # real clock: the extension enforces real time. Short backoffs keep the 429/503 tests quick.
        rules = settings.politeness.for_site({"backoff_initial_s": 0.3, **lib.site.politeness.overrides(),
                                              **(politeness or {})})
        pacer = Pacer(rules)
        run_id = f"run-{name}-{uuid.uuid4().hex[:6]}"
        before = list(browser.context.pages)
        driver = RelayDriver(hub, device_id=browser.device_id, run_id=run_id, origin=fx.url, pacer=pacer,
                             helpers=helper_names(settings.shared_dir))
        await driver.start(mode=mode, site_status=lib.site.automation.status, title=f"Test run on {name}",
                           hazards=final_hazards(lib.site),
                           politeness={"min_interval_s": rules.min_interval_s,
                                       "max_pages_per_run": rules.max_pages_per_run})
        started.append(driver)
        if user == "approves":
            approver = ui_approver(driver, browser.panel)
        elif user == "absent":
            approver = lambda d, fp: True  # noqa: E731 - the brain claims approval, nobody clicked
        ex = Executor(driver, site=lib.site, origin=fx.url, run_id=run_id,
                      guard=ServerGuard(guard_mode or mode, approver),  # type: ignore[arg-type]
                      pacer=pacer, target_timeout_s=3.0, wait_timeout_s=8.0)
        return Harness(fx, lib, driver, ex, pacer, None, None, kind="relay",  # type: ignore[arg-type]
                       agent_page=await browser.agent_page(before))

    try:
        yield _open
    finally:
        for d in started:
            await d.end("aborted", "test over")
