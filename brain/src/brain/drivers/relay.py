"""RelayDriver (SPEC §6.1): runs the executor through the user's extension.

Every CDP command and helper call becomes one protocol message to the
extension, which checks it against the relay allowlist and its own guards.
Refusals come back as error codes and are raised as the same exceptions
DirectCdpDriver raises, so the executor can't tell the two apart.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from brain.api.hub import Disconnected, Hub, RECONNECT_GRACE_S
from brain.drivers.base import CdpDriverBase, HelperFailed
from brain.drivers.gate import (
    DriverError, FinalActionBlocked, FocusMoved, NotAllowed, OriginNotGranted, OutsideViewport, PacingRefused, PasswordField,
    PaymentField, RunPaused,
)
from brain.exec.guard import Fingerprint
from brain.exec.pacing import Pacer

ERRORS: dict[str, type[DriverError]] = {
    "not_allowed": NotAllowed,
    "origin_not_granted": OriginNotGranted,
    "point_outside_viewport": OutsideViewport,
    "final_action_blocked": FinalActionBlocked,
    "focus_moved": FocusMoved,
    "password_field": PasswordField,
    "payment_field": PaymentField,
    "pacing": PacingRefused,
    "run_paused": RunPaused,
    "no_active_run": RunPaused,
}
RELAY_ONLY_HELPER_ERRORS = {"run_paused", "no_active_run", "unknown_helper"}


class RelayDriver(CdpDriverBase):
    def __init__(self, hub: Hub, *, device_id: str, run_id: str, origin: str, pacer: Pacer,
                 helpers: frozenset[str], request_timeout_s: float = 30.0) -> None:
        super().__init__(pacer=pacer, granted_origins={origin})
        self.hub = hub
        self.device_id = device_id
        self.run_id = run_id
        self.origin = origin
        self._helpers = helpers
        self.request_timeout_s = request_timeout_s
        self.handoff_done: asyncio.Event = asyncio.Event()
        self._approvals: list[dict[str, Any]] = []
        self.ended = False

    # ---- lifecycle -------------------------------------------------------------------

    async def start(self, *, mode: str, site_status: str, title: str, hazards: list[dict[str, Any]],
                    politeness: dict[str, Any]) -> None:
        """Ask the extension to open the agent tab. Raises hub.RunRefused."""
        msg = {"type": "run_start", "run_id": self.run_id, "origin": self.origin, "mode": mode,
               "site_status": site_status, "title": title, "hazards": hazards, "politeness": politeness}
        await self.hub.start_run(self.device_id, msg, self)

    async def end(self, status: str, summary: str = "") -> None:
        if self.ended:
            return
        self.ended = True
        try:
            conn = await self.hub.connection(self.device_id, timeout_s=2.0)
            await conn.send({"type": "run_end", "run_id": self.run_id, "status": status, "summary": summary[:500]})
        except Disconnected:
            pass
        finally:
            self.hub.end_run(self.run_id)

    async def step(self, text: str) -> None:
        """A plain-language line for the side panel's run view."""
        conn = await self.hub.connection(self.device_id)
        await conn.send({"type": "step", "run_id": self.run_id, "text": text})

    # ---- messages from the extension ---------------------------------------------------

    def on_message(self, msg: dict[str, Any]) -> None:
        t = msg["type"]
        if t == "cdp_event":
            self._track_event(msg["method"], msg["params"])
            self.events.append({"method": msg["method"], "params": msg["params"], "t": time.monotonic()})
        elif t == "run_paused":
            self.paused = msg["reason"]
        elif t == "approval":
            self._approvals.append(msg)
        elif t == "handoff_done":
            self.handoff_done.set()
        self.notify_soon()

    # ---- the relay surface ----------------------------------------------------------------

    async def _request(self, msg: dict[str, Any]) -> dict[str, Any]:
        try:
            conn = await self.hub.connection(self.device_id, timeout_s=RECONNECT_GRACE_S)
            return await conn.request({**msg, "run_id": self.run_id}, timeout_s=self.request_timeout_s)
        except Disconnected:
            raise DriverError("the extension disconnected and did not come back") from None
        except TimeoutError:
            raise DriverError(f"no reply from the extension to {msg.get('method') or msg.get('name')}") from None

    async def send(self, method: str, params: dict[str, Any] | None = None, *,
                   expect_focus: dict[str, Any] | None = None) -> dict[str, Any]:
        params = dict(params or {})
        if self.paused and self.paused != "dialog":
            raise RunPaused(f"run is paused ({self.paused})", reason=self.paused)
        self.relay_calls += 1
        msg: dict[str, Any] = {"type": "cdp", "method": method, "params": params}
        if expect_focus is not None:
            msg["expect_focus"] = {"role": expect_focus.get("role"), "name": expect_focus.get("name") or "",
                                   "tag": expect_focus.get("tag")}
        reply = await self._request(msg)
        self.bytes += len(json.dumps(params)) + len(json.dumps(reply))
        if "error" in reply:
            code = reply["error"]
            exc = ERRORS.get(code, DriverError)
            reason = self.paused if code in ("run_paused", "no_active_run") else None
            raise exc(f"{method}: refused by the extension ({code})", reason=reason or code)
        return reply.get("result") or {}

    async def helper(self, name: str, **args: Any) -> dict[str, Any]:
        if name not in self._helpers:
            raise NotAllowed(f"unknown helper {name!r}")
        if self.paused == "dialog":
            raise RunPaused("a dialog is open", reason="dialog")
        self.relay_calls += 1
        reply = await self._request({"type": "helper", "name": name, "args": args})
        self.bytes += len(json.dumps(args)) + len(json.dumps(reply))
        if "error" in reply:
            code = reply["error"]
            if code in RELAY_ONLY_HELPER_ERRORS:
                raise ERRORS.get(code, NotAllowed)(f"helper {name}: {code}", reason=self.paused or code)
            raise HelperFailed(code)
        result = reply.get("result")
        if name == "pageState" and isinstance(result, dict):
            self._note_url(result.get("url"))  # pushState isn't reported over the relay
        return result

    # ---- approvals (SPEC §4.6) -------------------------------------------------------------

    async def request_approval(self, fp: Fingerprint, summary: str, timeout_s: float = 300.0) -> bool:
        """Show the approval card in the side panel; True only if the user clicked Approve.

        The extension also keeps its own token: this answer alone lets nothing through.
        """
        seen = len(self._approvals)
        conn = await self.hub.connection(self.device_id)
        await conn.send({"type": "request_approval", "run_id": self.run_id, "summary": summary[:300],
                         "fingerprint": {"origin": fp.origin, "path": fp.path, "role": fp.role, "name": fp.name}})
        ok = await self._wait_until(lambda: len(self._approvals) > seen or self.paused is not None, timeout_s)
        if not ok or len(self._approvals) <= seen:
            return False
        return self._approvals[seen]["decision"] == "approve"
