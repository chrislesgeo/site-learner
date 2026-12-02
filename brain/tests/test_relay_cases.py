"""shared/relay-cases.json against the brain's relay gate (the extension runs the same file)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from brain.config import PolitenessRules
from brain.drivers.gate import DriverError, RelayGate, RunGuardState
from brain.exec.guard import Fingerprint
from brain.exec.pacing import FakeClock, Pacer

ROOT = Path(__file__).resolve().parents[2]
DOC = json.loads((ROOT / "shared" / "relay-cases.json").read_text(encoding="utf-8"))
ALLOW = json.loads((ROOT / "shared" / "relay-allowlist.json").read_text(encoding="utf-8"))


def resolve_refs(v: Any) -> Any:
    """"$name" refers to a top-level entry of the cases file."""
    if isinstance(v, str) and v.startswith("$"):
        return resolve_refs(DOC[v[1:]])
    if isinstance(v, dict):
        return {k: resolve_refs(x) for k, x in v.items()}
    if isinstance(v, list):
        return [resolve_refs(x) for x in v]
    return v


def case_of(c: dict[str, Any]) -> dict[str, Any]:
    return resolve_refs({**DOC["defaults"], **c})


class CasePage:
    def __init__(self, c: dict[str, Any]) -> None:
        self.c = c

    async def current_url(self) -> str:
        return self.c["url"]

    async def history_url(self, entry_id: int) -> str | None:
        return self.c["history"].get(str(entry_id))

    async def viewport(self) -> dict[str, Any]:
        return self.c["viewport"]

    async def hit_test(self, x: float, y: float) -> dict[str, Any]:
        return self.c["hit"]

    async def focus_info(self) -> dict[str, Any]:
        return self.c["focus"]


@pytest.mark.parametrize("raw", DOC["cases"], ids=[c["name"] for c in DOC["cases"]])
async def test_relay_case(raw: dict[str, Any]) -> None:
    c = case_of(raw)
    clock = FakeClock()
    pacer = Pacer(PolitenessRules(min_interval_s=c["min_interval_s"], max_pages_per_run=c["max_pages"]),
                  clock=clock, sleep=clock.sleep)
    if c["last_navigation_s_ago"] is not None:
        pacer.last_navigation = clock.now - c["last_navigation_s_ago"]
    pacer.pages = c["pages"]
    run = RunGuardState(c["run_id"], c["mode"], set(c["granted"]), pacer)
    for t in c["tokens"]:
        run.approvals.grant(Fingerprint(**t))
    gate = RelayGate(ALLOW, run)
    try:
        await gate.check(c["method"], c["params"], CasePage(c), expect_focus=c.get("expect_focus"))
        got = "ok"
    except DriverError as e:
        got = e.code
    assert got == c["expect"]
    assert bool(run.approvals.used) == bool(c.get("token_used"))


def test_cases_cover_every_check() -> None:
    used = {chk for cmd in ALLOW["commands"].values() for chk in cmd["checks"]}
    methods = {c["method"] for c in DOC["cases"]}
    for name, cmd in ALLOW["commands"].items():
        if cmd["checks"]:
            assert name in methods, f"no case for {name}"
    assert used  # sanity
