"""The WebSocket hub (SPEC §4.2, §5): extensions connect here; runs go out to them.

    POST /pair {code, device_id}  ->  {token}        (403 on a wrong or expired code)
    WS   /ws                       first message must be {type: "auth", token}

A device's connection can drop and come back (the service worker reconnects
with backoff). A run survives a reconnect shorter than RECONNECT_GRACE_S;
after that its RelayDriver gives up and the run is aborted.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from brain.api import protocol
from brain.api.devices import DeviceStore

log = logging.getLogger(__name__)

AUTH_TIMEOUT_S = 10.0
AUTH_FAILED = 4401
RECONNECT_GRACE_S = 15.0


class Disconnected(Exception):
    pass


@dataclass
class Connection:
    ws: WebSocket
    device_id: str
    hello: dict[str, Any] | None = None
    last_ping: float = field(default_factory=time.monotonic)
    pings: int = 0
    _next_id: int = 1
    _pending: dict[int, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    _send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    closed: bool = False

    async def send(self, msg: dict[str, Any]) -> None:
        if self.closed:
            raise Disconnected(self.device_id)
        async with self._send_lock:
            try:
                await self.ws.send_text(json.dumps(msg))
            except Exception as e:  # noqa: BLE001 - any send failure means the socket is gone
                self.closed = True
                raise Disconnected(self.device_id) from e

    async def request(self, msg: dict[str, Any], timeout_s: float = 30.0) -> dict[str, Any]:
        """Send a cdp / helper message and wait for the result with the same id."""
        rid = self._next_id
        self._next_id += 1
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self.send({**msg, "id": rid})
            return await asyncio.wait_for(fut, timeout_s)
        finally:
            self._pending.pop(rid, None)

    def resolve(self, msg: dict[str, Any]) -> None:
        fut = self._pending.get(msg.get("id", -1))
        if fut and not fut.done():
            fut.set_result(msg)

    def fail_pending(self) -> None:
        self.closed = True
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(Disconnected(self.device_id))


class Hub:
    def __init__(self, devices: DeviceStore) -> None:
        self.devices = devices
        self.connections: dict[str, Connection] = {}
        self.drivers: dict[str, Any] = {}  # run_id -> RelayDriver
        self._run_replies: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._changed = asyncio.Condition()
        # hooks set by the job board (learn/jobs.py): recording uploads, accepted jobs
        self.on_recording: Any = None
        self.on_job_accept: Any = None
        self.app = self._make_app()

    # ---- connections ------------------------------------------------------------------

    async def _notify(self) -> None:
        async with self._changed:
            self._changed.notify_all()

    async def connection(self, device_id: str | None = None, timeout_s: float = RECONNECT_GRACE_S) -> Connection:
        """The live connection of a device (or of any device), waiting up to timeout_s for it."""

        def find() -> Connection | None:
            for c in self.connections.values():
                if not c.closed and c.hello is not None and (device_id is None or c.device_id == device_id):
                    return c
            return None

        async with self._changed:
            try:
                await asyncio.wait_for(self._changed.wait_for(lambda: find() is not None), timeout_s)
            except TimeoutError:
                raise Disconnected(device_id or "any device") from None
            conn = find()
            assert conn is not None
            return conn

    async def drop(self, device_id: str, code: int = 1012, reason: str = "brain restarting") -> None:
        """Close a device's connection (it will reconnect with backoff)."""
        conn = self.connections.get(device_id)
        if conn is None:
            return
        conn.fail_pending()
        try:
            await conn.ws.close(code=code, reason=reason)
        except RuntimeError:
            pass

    # ---- runs -------------------------------------------------------------------------

    async def start_run(self, device_id: str, msg: dict[str, Any], driver: Any, timeout_s: float = 15.0) -> None:
        """Send run_start and wait for run_started. Raises RunRefused."""
        run_id = msg["run_id"]
        protocol.parse_brain_message(msg)  # never send what the contract doesn't allow
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._run_replies[run_id] = fut
        self.drivers[run_id] = driver
        try:
            conn = await self.connection(device_id)
            await conn.send(msg)
            reply = await asyncio.wait_for(fut, timeout_s)
        except BaseException:
            self.drivers.pop(run_id, None)
            raise
        finally:
            self._run_replies.pop(run_id, None)
        if reply["type"] == "run_refused":
            self.drivers.pop(run_id, None)
            raise RunRefused(reply["reason"], reply.get("message") or "")

    def end_run(self, run_id: str) -> None:
        self.drivers.pop(run_id, None)

    # ---- incoming ---------------------------------------------------------------------

    async def _dispatch(self, conn: Connection, raw: dict[str, Any]) -> None:
        try:
            protocol.parse_extension_message(raw)
        except ValidationError:
            log.warning("dropping invalid message from %s: %s", conn.device_id, str(raw)[:200])
            return
        t = raw["type"]
        if t == "ping":
            conn.last_ping = time.monotonic()
            conn.pings += 1
        elif t == "hello":
            conn.hello = raw
            await self._notify()
        elif t in ("cdp_result", "helper_result"):
            conn.resolve(raw)
        elif t in ("run_started", "run_refused"):
            fut = self._run_replies.get(raw["run_id"])
            if fut and not fut.done():
                fut.set_result(raw)
        elif t == "recording":
            if self.on_recording is not None:
                await self.on_recording(conn.device_id, raw["recording"])
        elif t == "job_accept":
            if self.on_job_accept is not None:
                await self.on_job_accept(conn.device_id, raw["job_ids"])
        else:
            driver = self.drivers.get(raw.get("run_id", ""))
            if driver is not None:
                driver.on_message(raw)

    # ---- the app ----------------------------------------------------------------------

    def _make_app(self) -> FastAPI:
        app = FastAPI(title="site-learner brain")
        app.add_middleware(CORSMiddleware, allow_origin_regex=r"^chrome-extension://[a-p]{32}$",
                           allow_methods=["POST"], allow_headers=["content-type"])

        @app.post("/pair")
        async def pair(body: dict[str, Any]) -> JSONResponse:
            code, device_id = str(body.get("code", "")), str(body.get("device_id", ""))
            if not device_id or len(device_id) > 100:
                return JSONResponse({"error": "bad_request"}, status_code=400)
            token = self.devices.pair(code, device_id)
            if token is None:
                return JSONResponse({"error": "bad_code"}, status_code=403)
            return JSONResponse({"token": token, "device_id": device_id})

        @app.get("/health")
        async def health() -> dict[str, Any]:
            return {"ok": True, "devices": len([c for c in self.connections.values() if not c.closed])}

        @app.websocket("/ws")
        async def ws_endpoint(ws: WebSocket) -> None:
            await ws.accept()
            try:
                first = json.loads(await asyncio.wait_for(ws.receive_text(), AUTH_TIMEOUT_S))
                device_id = self.devices.device_for(str(first.get("token", ""))) if first.get("type") == "auth" else None
            except (TimeoutError, ValueError, WebSocketDisconnect):
                device_id = None
            if device_id is None:
                await ws.close(code=AUTH_FAILED, reason="auth failed")
                return
            old = self.connections.get(device_id)
            if old:
                old.fail_pending()
            conn = Connection(ws, device_id)
            self.connections[device_id] = conn
            try:
                while True:
                    text = await ws.receive_text()
                    try:
                        raw = json.loads(text)
                    except ValueError:
                        continue
                    if isinstance(raw, dict):
                        await self._dispatch(conn, raw)
            except WebSocketDisconnect:
                pass
            finally:
                conn.fail_pending()
                if self.connections.get(device_id) is conn:
                    del self.connections[device_id]
                await self._notify()

        return app


class RunRefused(Exception):
    def __init__(self, reason: str, message: str = "") -> None:
        super().__init__(f"{reason}: {message}" if message else reason)
        self.reason = reason
