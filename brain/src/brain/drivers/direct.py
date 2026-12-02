"""DirectCdpDriver (SPEC §6.1): bundled Chromium, driven only through a CDP session.

Playwright launches the browser and opens one page; after that every command
goes over a CDP session, and every command the executor sends passes the same
relay gate the extension enforces (`drivers/gate.py`). Fixture tests therefore
exercise the surface real runs have.

Page helpers run in an isolated world, as in the extension. The extension
injects them with chrome.scripting; here the driver itself (never the
executor) uses `Page.createIsolatedWorld` + `Runtime.evaluate`, and only ever
evaluates the bundle or the fixed template

    SiteLearnerHelpers.invoke(<helper name>, <JSON args>)

`send()` - the executor's path - rejects `Runtime.*` like the relay does.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from playwright.async_api import CDPSession, Error as PlaywrightError, async_playwright

from brain.drivers.gate import DriverError, NotAllowed, RelayGate, RunGuardState, RunPaused, origin_of

WORLD_NAME = "site-learner"
VIEWPORT = {"width": 1280, "height": 800}


def helper_names(shared_dir: Path) -> frozenset[str]:
    """The helpers the protocol lets the brain call (shared/protocol.schema.json)."""
    schema = json.loads((shared_dir / "protocol.schema.json").read_text(encoding="utf-8"))
    return frozenset(schema["$defs"]["Helper"]["properties"]["name"]["enum"])


class HelperFailed(DriverError):
    code = "helper_failed"

    def __init__(self, helper_code: str, message: str) -> None:
        super().__init__(f"{helper_code}: {message}", helper_code=helper_code)
        self.helper_code = helper_code


class NavigationFailed(DriverError):
    code = "navigation_failed"


# Key definitions for Input.dispatchKeyEvent. Fixed per key, sent at a fixed
# rate: for compatibility, not to look human (hard rule 6).
KEYS: dict[str, dict[str, Any]] = {
    "Enter": {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"},
    "Escape": {"key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27},
    "Tab": {"key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9},
    "Space": {"key": " ", "code": "Space", "windowsVirtualKeyCode": 32, "text": " "},
    "Backspace": {"key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8},
    "ArrowDown": {"key": "ArrowDown", "code": "ArrowDown", "windowsVirtualKeyCode": 40},
    "ArrowUp": {"key": "ArrowUp", "code": "ArrowUp", "windowsVirtualKeyCode": 38},
    # select the focused field's text (used before insertText to replace a value)
    "SelectAll": {"key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "modifiers": 2, "commands": ["selectAll"]},
}


class DirectCdpDriver:
    def __init__(self, cdp: CDPSession, gate: RelayGate, bundle: str, helpers: frozenset[str]) -> None:
        self._cdp = cdp
        self.gate = gate
        self.run: RunGuardState = gate.run
        self._bundle = bundle
        self._helpers = helpers
        self._ctx: int | None = None
        self._main_frame: str | None = None
        self._url = "about:blank"
        self._loads = 0
        self._navigations = 0
        self._changed = asyncio.Condition()
        self.paused: str | None = None
        self.dialog: dict[str, Any] | None = None
        self.events: list[dict[str, Any]] = []  # forwarded events, as the relay would send them
        self.relay_calls = 0
        self.navigation_log: list[dict[str, Any]] = []  # main-frame URL changes, for traces
        self.bytes = 0
        self._page_for_tests: Any = None  # Playwright page; tests use it to act as the user

    # ---- lifecycle ------------------------------------------------------------

    @classmethod
    @asynccontextmanager
    async def launch(cls, *, run: RunGuardState, allowlist: Path, bundle: Path, shared_dir: Path,
                     headless: bool = True) -> AsyncIterator[DirectCdpDriver]:
        """Bundled Chromium (never a real profile: a fresh temporary one)."""
        if not bundle.is_file():
            raise FileNotFoundError(f"page helper bundle not found: {bundle} (run `pnpm -r build`)")
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=headless)
            try:
                context = await browser.new_context(viewport=VIEWPORT)
                page = await context.new_page()
                # Keep dialogs open for "the user" (Playwright would auto-dismiss them otherwise).
                page.on("dialog", lambda d: None)
                cdp = await context.new_cdp_session(page)
                driver = cls(cdp, RelayGate.load(allowlist, run), bundle.read_text(encoding="utf-8"),
                             helper_names(shared_dir))
                driver._page_for_tests = page  # only tests use this, to act as the user
                await driver._start()
                yield driver
            finally:
                await browser.close()

    async def _start(self) -> None:
        for ev in ("Page.frameNavigated", "Page.loadEventFired", "Page.domContentEventFired",
                   "Page.lifecycleEvent", "Page.javascriptDialogOpening", "Page.javascriptDialogClosed",
                   "Page.navigatedWithinDocument"):
            self._cdp.on(ev, lambda params, ev=ev: self._on_event(ev, params))
        await self.send("Page.enable", {})
        tree = await self._raw("Page.getFrameTree", {})
        self._main_frame = tree["frameTree"]["frame"]["id"]

    def _on_event(self, method: str, params: dict[str, Any]) -> None:
        if method == "Page.frameNavigated":
            frame = params.get("frame", {})
            if frame.get("parentId"):
                return
            self._main_frame = frame.get("id", self._main_frame)
            self._url = frame.get("url", self._url)
            self._ctx = None  # the isolated world died with the old document
            self._navigations += 1
            self.navigation_log.append({"t": time.monotonic(), "url": self._url, "kind": "document"})
            self.run.pacer.note_navigation()
            if (origin_of(self._url) not in self.run.granted_origins
                    and not self._url.startswith(("about:", "chrome-error:"))):
                self.paused = "off_origin"
        elif method == "Page.navigatedWithinDocument":  # pushState / hash: internal only, not forwarded
            if params.get("frameId") == self._main_frame:
                self._url = params.get("url", self._url)
                self.navigation_log.append({"t": time.monotonic(), "url": self._url, "kind": "same_document"})
        elif method == "Page.loadEventFired":
            self._loads += 1
        elif method == "Page.javascriptDialogOpening":
            self.dialog = params
            self.paused = self.paused or "dialog"
        elif method == "Page.javascriptDialogClosed":
            self.dialog = None
            if self.paused == "dialog":
                self.paused = None
        if self.gate.forwards_event(method):
            self.events.append({"method": method, "params": params, "t": time.monotonic()})
        asyncio.get_running_loop().create_task(self._notify())

    async def _notify(self) -> None:
        async with self._changed:
            self._changed.notify_all()

    async def _wait_until(self, pred: Callable[[], bool], timeout_s: float) -> bool:
        async with self._changed:
            try:
                await asyncio.wait_for(self._changed.wait_for(pred), timeout_s)
                return True
            except TimeoutError:
                return pred()

    # ---- raw CDP (driver internals only) -----------------------------------------

    async def _raw(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self._cdp.send(method, params)
        except PlaywrightError as e:
            raise DriverError(f"{method}: {e.message}") from None

    # ---- the relay surface ---------------------------------------------------------

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """One relayed command: allowlist + checks, then CDP. The executor's only raw path."""
        params = dict(params or {})
        if self.paused and method != "Page.enable":
            raise RunPaused(f"run is paused ({self.paused})", reason=self.paused)
        await self.gate.check(method, params, self)
        self.relay_calls += 1
        if method.startswith("Input."):
            result = await self._input(method, params)
        else:
            result = await self._raw(method, params)
        self.bytes += len(json.dumps(params)) + len(json.dumps(result))
        return result

    async def _input(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """An Input.* command does not return while a JS dialog blocks the page.
        If a dialog opens first, return: the run is paused for the user, and the
        command completes in the background once they answer it."""
        task = asyncio.ensure_future(self._raw(method, params))
        task.add_done_callback(lambda _t: asyncio.ensure_future(self._notify()))
        await self._wait_until(lambda: task.done() or self.dialog is not None, 30.0)
        if task.done():
            return task.result()
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
        return {}

    async def helper(self, name: str, **args: Any) -> dict[str, Any]:
        """Call a bundled page helper by name (the protocol's `helper` message)."""
        if name not in self._helpers:
            raise NotAllowed(f"unknown helper {name!r}")
        if self.paused == "dialog":
            raise RunPaused("a dialog is open", reason="dialog")
        self.relay_calls += 1
        result = await self._invoke(name, args)
        self.bytes += len(json.dumps(args)) + len(json.dumps(result))
        return result

    # ---- PageDriver (SPEC §6.1) ------------------------------------------------------

    async def navigate(self, url: str, timeout_s: float = 15.0) -> dict[str, Any]:
        loads = self._loads
        r = await self.send("Page.navigate", {"url": url})
        if r.get("errorText"):
            raise NavigationFailed(f"{url}: {r['errorText']}")
        if r.get("loaderId"):  # a new document: wait for its load event
            await self._wait_until(lambda: self._loads > loads or self.paused is not None, timeout_s)
        return r

    async def reload(self, timeout_s: float = 15.0) -> None:
        loads = self._loads
        await self.send("Page.reload", {})
        await self._wait_until(lambda: self._loads > loads or self.paused is not None, timeout_s)

    async def click(self, x: float, y: float) -> None:
        await self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        await self.send("Input.dispatchMouseEvent",
                        {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
        await self.send("Input.dispatchMouseEvent",
                        {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})

    async def hover(self, x: float, y: float) -> None:
        await self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})

    async def scroll(self, x: float, y: float, delta_y: float) -> None:
        await self.send("Input.dispatchMouseEvent",
                        {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": delta_y})

    async def insert_text(self, text: str) -> None:
        await self.send("Input.insertText", {"text": text})

    async def type_keys(self, text: str, interval_s: float = 0.03) -> None:
        """Type one key event per character at a fixed rate, for fields that ignore
        Input.insertText (CLAUDE.md: compatibility, not to look human)."""
        for ch in text:
            k: dict[str, Any] = {"key": ch, "text": ch, "unmodifiedText": ch}
            if ch == " ":
                k |= {"code": "Space", "windowsVirtualKeyCode": 32}
            await self.send("Input.dispatchKeyEvent", {"type": "keyDown", **k})
            await self.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": ch})
            await asyncio.sleep(interval_s)

    async def press(self, key: str) -> None:
        try:
            k = KEYS[key]
        except KeyError:
            raise NotAllowed(f"unsupported key {key!r}") from None
        down_type = "keyDown" if "text" in k else "rawKeyDown"
        await self.send("Input.dispatchKeyEvent", {"type": down_type, **k})
        up = {f: v for f, v in k.items() if f not in ("text", "commands")}
        await self.send("Input.dispatchKeyEvent", {"type": "keyUp", **up})

    async def wait_event(self, method: str, timeout_s: float) -> dict[str, Any]:
        seen = len(self.events)
        ok = await self._wait_until(lambda: any(e["method"] == method for e in self.events[seen:]), timeout_s)
        if not ok:
            raise TimeoutError(f"no {method} within {timeout_s}s")
        return next(e for e in self.events[seen:] if e["method"] == method)["params"]

    async def current_url(self) -> str:
        return self._url

    @property
    def navigations(self) -> int:
        return self._navigations

    async def wait_for_load(self, since_loads: int, timeout_s: float) -> bool:
        return await self._wait_until(lambda: self._loads > since_loads, timeout_s)

    @property
    def loads(self) -> int:
        return self._loads

    # ---- GatePage (what the gate looks at; local in the extension, not relayed) -------

    async def history_url(self, entry_id: int) -> str | None:
        h = await self._raw("Page.getNavigationHistory", {})
        return next((e["url"] for e in h["entries"] if e["id"] == entry_id), None)

    async def viewport(self) -> dict[str, Any]:
        return await self._world_call("SiteLearnerHelpers.viewport()")

    async def hit_test(self, x: float, y: float) -> dict[str, Any]:
        return await self._invoke("hitTest", {"x": x, "y": y, "hazards": self.run.hazards})

    async def focus_info(self) -> dict[str, Any]:
        return await self._invoke("focusInfo", {"hazards": self.run.hazards})

    # ---- isolated world ------------------------------------------------------------------

    async def _world(self) -> int:
        if self._ctx is None:
            r = await self._raw("Page.createIsolatedWorld",
                                {"frameId": self._main_frame, "worldName": WORLD_NAME, "grantUniveralAccess": False})
            ctx = r["executionContextId"]
            r = await self._raw("Runtime.evaluate", {"expression": self._bundle, "contextId": ctx,
                                                     "returnByValue": True})
            if "exceptionDetails" in r:
                raise DriverError(f"helper bundle failed to load: {r['exceptionDetails'].get('text')}")
            self._ctx = ctx
        return self._ctx

    async def _world_call(self, expression: str) -> Any:
        last = ""
        for _ in range(4):
            try:
                ctx = await self._world()
                r = await self._raw("Runtime.evaluate",
                                    {"expression": expression, "contextId": ctx, "returnByValue": True})
            except DriverError as e:  # context gone mid-navigation: make a new world and retry
                last = str(e)
                self._ctx = None
                await asyncio.sleep(0.1)
                continue
            if "exceptionDetails" in r:
                last = r["exceptionDetails"].get("text", "exception")
                self._ctx = None
                await asyncio.sleep(0.1)
                continue
            return r["result"].get("value")
        raise DriverError(f"isolated world call failed: {last}")

    async def _invoke(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        expr = f"SiteLearnerHelpers.invoke({json.dumps(name)}, {json.dumps(args)})"
        env = await self._world_call(expr)
        if not isinstance(env, dict):
            raise DriverError(f"helper {name} returned {env!r}")
        if not env.get("ok"):
            err = env.get("error") or {}
            raise HelperFailed(err.get("code", "helper_failed"), err.get("message", ""))
        return env["result"]
