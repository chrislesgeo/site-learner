"""Browser sessions: Chromium (launched) or Lightpanda (CDP).

    async with BrowserSession("chromium", politeness=pol) as s:
        await s.page.goto(...)

Chromium: blocks images/fonts/media, and (when given a Politeness) aborts any
main-frame navigation to a URL the allowlist or robots.txt forbids.
Lightpanda: connects over CDP, loads cookies from the storage state with
add_cookies (new contexts start empty). One page per connection.
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Route,
    async_playwright,
)

from site_learner.browser.politeness import Politeness

Engine = Literal["chromium", "lightpanda"]

BLOCKED_RESOURCE_TYPES = frozenset({"image", "font", "media"})
DEFAULT_CDP_URL = "http://127.0.0.1:9222"


def lightpanda_cdp_url() -> str:
    return os.environ.get("LIGHTPANDA_CDP_URL", DEFAULT_CDP_URL)


def lightpanda_available(cdp_url: str | None = None, timeout: float = 0.5) -> bool:
    """True if something is listening on the Lightpanda CDP port."""
    u = urlsplit(cdp_url or lightpanda_cdp_url())
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 9222), timeout=timeout):
            return True
    except OSError:
        return False


class BrowserSession:
    def __init__(
        self,
        engine: Engine = "chromium",
        *,
        storage_state: Path | None = None,
        block_resources: bool = True,
        politeness: Politeness | None = None,
        headless: bool = True,
        cdp_url: str | None = None,
    ) -> None:
        self.engine = engine
        self.storage_state = storage_state
        self.block_resources = block_resources
        self.politeness = politeness
        self.headless = headless
        self.cdp_url = cdp_url or lightpanda_cdp_url()
        self.blocked_requests: list[str] = []
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None

    @property
    def page(self) -> Page:
        if self._page is None:
            raise RuntimeError("session not started")
        return self._page

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise RuntimeError("session not started")
        return self._context

    async def __aenter__(self) -> BrowserSession:
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        try:
            if self.engine == "chromium":
                await self._start_chromium()
            else:
                await self._start_lightpanda()
        except BaseException:
            await self.close()
            raise

    async def _start_chromium(self) -> None:
        assert self._pw
        self._browser = await self._pw.chromium.launch(headless=self.headless)
        state = str(self.storage_state) if self.storage_state else None
        self._context = await self._browser.new_context(storage_state=state)
        if self.block_resources or self.politeness:
            await self._context.route("**/*", self._route)
        self._page = await self._context.new_page()

    async def _start_lightpanda(self) -> None:
        assert self._pw
        try:
            self._browser = await self._pw.chromium.connect_over_cdp(self.cdp_url)
        except Exception:
            # Some builds only answer on the websocket URL.
            ws = self.cdp_url.replace("http://", "ws://").replace("https://", "wss://")
            self._browser = await self._pw.chromium.connect_over_cdp(ws)
        contexts = self._browser.contexts
        self._context = contexts[0] if contexts else await self._browser.new_context()
        if self.storage_state:
            data = json.loads(Path(self.storage_state).read_text(encoding="utf-8"))
            if data.get("cookies"):
                await self._context.add_cookies(data["cookies"])
        self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()

    async def _route(self, route: Route) -> None:
        req = route.request
        if self.block_resources and req.resource_type in BLOCKED_RESOURCE_TYPES:
            self.blocked_requests.append(req.url)
            await route.abort("blockedbyclient")
            return
        if self.politeness and req.is_navigation_request() and req.frame.parent_frame is None:
            reason = await self.politeness.url_permitted(req.url)
            if reason:
                self.politeness.blocked_navigations.append((req.url, reason))
                await route.abort("blockedbyclient")
                return
        await route.continue_()

    async def save_storage_state(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.context.storage_state(path=str(path))

    async def close(self) -> None:
        for closer in (
            self._context.close if self._context and self.engine == "chromium" else None,
            self._browser.close if self._browser else None,
            self._pw.stop if self._pw else None,
        ):
            if closer is None:
                continue
            try:
                await closer()
            except Exception:
                pass
        self._page = self._context = self._browser = self._pw = None
