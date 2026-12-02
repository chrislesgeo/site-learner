"""What DirectCdpDriver and RelayDriver share (SPEC §6.1).

Subclasses provide `send` (one relayed CDP command) and `helper` (one page
helper call). This base turns those into the PageDriver primitives - the same
mouse, key and navigation sequences whichever way they travel - and keeps the
page bookkeeping that the events drive: current URL, navigations, loads,
dialogs, the off-origin pause and pacing.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from brain.drivers.gate import DriverError, NotAllowed, origin_of
from brain.exec.pacing import Pacer


class HelperFailed(DriverError):
    code = "helper_failed"

    def __init__(self, helper_code: str, message: str = "") -> None:
        super().__init__(f"{helper_code}: {message}" if message else helper_code, helper_code=helper_code)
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


class CdpDriverBase:
    def __init__(self, *, pacer: Pacer, granted_origins: set[str]) -> None:
        self.pacer = pacer
        self.granted_origins = granted_origins
        self._url = "about:blank"
        self._main_frame: str | None = None
        self._loads = 0
        self._navigations = 0
        self._changed = asyncio.Condition()
        self.paused: str | None = None
        self.dialog: dict[str, Any] | None = None
        self.events: list[dict[str, Any]] = []  # forwarded events, as the relay sends them
        self.navigation_log: list[dict[str, Any]] = []  # main-frame URL changes, for traces
        self.relay_calls = 0
        self.bytes = 0

    # ---- to implement ------------------------------------------------------------------

    async def send(self, method: str, params: dict[str, Any] | None = None, *,
                   expect_focus: dict[str, Any] | None = None) -> dict[str, Any]:
        raise NotImplementedError

    async def helper(self, name: str, **args: Any) -> dict[str, Any]:
        raise NotImplementedError

    # ---- events ------------------------------------------------------------------------

    def _track_event(self, method: str, params: dict[str, Any]) -> None:
        """Update page bookkeeping from one CDP event."""
        if method == "Page.frameNavigated":
            frame = params.get("frame", {})
            if frame.get("parentId"):
                return
            self._main_frame = frame.get("id", self._main_frame)
            self._url = frame.get("url", self._url)
            self._navigations += 1
            self.navigation_log.append({"t": time.monotonic(), "url": self._url, "kind": "document"})
            self.pacer.note_navigation()
            if (origin_of(self._url) not in self.granted_origins
                    and not self._url.startswith(("about:", "chrome-error:"))):
                self.paused = "off_origin"
        elif method == "Page.navigatedWithinDocument":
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

    def _note_url(self, url: str | None) -> None:
        """A URL seen in a helper result (catches pushState the relay doesn't report)."""
        if url and url != self._url and not url.startswith("about:"):
            self._url = url

    def notify_soon(self) -> None:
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

    # ---- PageDriver (SPEC §6.1) ----------------------------------------------------------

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

    async def insert_text(self, text: str, expect_focus: dict[str, Any] | None = None) -> None:
        await self.send("Input.insertText", {"text": text}, expect_focus=expect_focus)

    async def type_keys(self, text: str, interval_s: float = 0.03, expect_focus: dict[str, Any] | None = None) -> None:
        """One key event per character at a fixed rate, for fields that ignore
        Input.insertText (CLAUDE.md: compatibility, not to look human)."""
        for ch in text:
            k: dict[str, Any] = {"key": ch, "text": ch, "unmodifiedText": ch}
            if ch == " ":
                k |= {"code": "Space", "windowsVirtualKeyCode": 32}
            await self.send("Input.dispatchKeyEvent", {"type": "keyDown", **k}, expect_focus=expect_focus)
            await self.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": ch})
            await asyncio.sleep(interval_s)

    async def press(self, key: str, expect_focus: dict[str, Any] | None = None) -> None:
        try:
            k = KEYS[key]
        except KeyError:
            raise NotAllowed(f"unsupported key {key!r}") from None
        down_type = "keyDown" if "text" in k else "rawKeyDown"
        await self.send("Input.dispatchKeyEvent", {"type": down_type, **k}, expect_focus=expect_focus)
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

    @property
    def loads(self) -> int:
        return self._loads

    async def wait_for_load(self, since_loads: int, timeout_s: float) -> bool:
        return await self._wait_until(lambda: self._loads > since_loads, timeout_s)
