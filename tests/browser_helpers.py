"""Shared setup for browser tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from site_learner.browser.actions import Actions
from site_learner.browser.guard import Guard, GuardMode
from site_learner.browser.politeness import Politeness
from site_learner.browser.session import BrowserSession, Engine
from site_learner.config import Settings


@dataclass
class Rig:
    session: BrowserSession
    actions: Actions
    guard: Guard
    politeness: Politeness


@asynccontextmanager
async def rig(
    settings: Settings,
    base_url: str,
    *,
    engine: Engine = "chromium",
    mode: GuardMode = "explore",
    guard: Guard | None = None,
    politeness: Politeness | None = None,
    budget: int | None = None,
    **session_kw: object,
) -> AsyncIterator[Rig]:
    pol = politeness or Politeness(
        settings.politeness.for_domain("127.0.0.1"), settings.allowlist, budget=budget
    )
    g = guard or Guard(mode)
    async with BrowserSession(engine, politeness=pol, **session_kw) as s:  # type: ignore[arg-type]
        yield Rig(s, Actions(s.page, guard=g, politeness=pol, base_url=base_url, timeout_ms=8000), g, pol)
