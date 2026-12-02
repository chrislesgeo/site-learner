"""Pairing codes and device tokens (SPEC §4.2).

A pairing code is 6 digits, lives 5 minutes and works once. Pairing returns a
device token; only its SHA-256 is stored (state/devices.json, gitignored), so
the file alone can't be used to connect.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

CODE_TTL_S = 300


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class DeviceStore:
    path: Path | None = None  # None: in memory (tests)
    clock: object = time.monotonic
    _codes: dict[str, float] = field(default_factory=dict)
    _devices: dict[str, str] = field(default_factory=dict)  # token hash -> device_id

    def __post_init__(self) -> None:
        if self.path and self.path.is_file():
            self._devices = json.loads(self.path.read_text(encoding="utf-8")).get("devices", {})

    def _now(self) -> float:
        return self.clock()  # type: ignore[operator]

    def new_code(self) -> str:
        now = self._now()
        self._codes = {c: t for c, t in self._codes.items() if t > now}
        code = f"{secrets.randbelow(1_000_000):06d}"
        while code in self._codes:
            code = f"{secrets.randbelow(1_000_000):06d}"
        self._codes[code] = now + CODE_TTL_S
        return code

    def pair(self, code: str, device_id: str) -> str | None:
        """Exchange a valid code for a new device token (once)."""
        expires = self._codes.pop(code, None)
        if expires is None or expires < self._now():
            return None
        token = secrets.token_urlsafe(32)
        self._devices[_hash(token)] = device_id
        self._save()
        return token

    def device_for(self, token: str) -> str | None:
        return self._devices.get(_hash(token))

    def revoke(self, device_id: str) -> None:
        self._devices = {h: d for h, d in self._devices.items() if d != device_id}
        self._save()

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"devices": self._devices}, indent=1), encoding="utf-8")
