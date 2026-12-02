"""Recordings on disk: recordings/<id>.json (gitignored, retention-limited).

Every recording is validated against the schema (a `secret` event can't carry
a value), checked again for anything that looks like a secret, and scrubbed of
personal data before it is written (CLAUDE.md hard rules 9 and 10).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from brain.skills.schema import InputEvent, Recording, dump
from brain.skills.scrub import Scrubber


class RecordingRejected(ValueError):
    pass


class RecordingStore:
    def __init__(self, directory: Path, scrubber: Scrubber | None = None) -> None:
        self.dir = directory
        self.scrubber = scrubber or Scrubber()

    def path(self, recording_id: str) -> Path:
        return self.dir / f"{recording_id}.json"

    def save(self, raw: dict[str, Any]) -> Recording:
        try:
            rec = Recording.model_validate(raw)
        except Exception as e:  # noqa: BLE001 - report the schema problem to the uploader
            raise RecordingRejected(f"not a valid recording: {e}") from None
        for ev in rec.events:
            if isinstance(ev, InputEvent) and ev.value_kind == "secret" and ev.value:
                raise RecordingRejected("a secret field carries a value")  # the model forbids it too
        doc = self.scrubber.scrub(dump(rec))
        rec = Recording.model_validate(doc)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path(rec.recording_id).write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
        return rec

    def load(self, recording_id: str) -> Recording:
        return Recording.model_validate(json.loads(self.path(recording_id).read_text(encoding="utf-8")))

    def purge(self, days: int, now: float | None = None) -> list[str]:
        """Delete recordings older than `days` (config/retention.yaml recordings_days)."""
        cutoff = (now or time.time()) - days * 86400
        gone = []
        for f in self.dir.glob("rec_*.json") if self.dir.is_dir() else []:
            if f.stat().st_mtime < cutoff:
                f.unlink()
                gone.append(f.stem)
        return gone
