"""Targets: one element described by several locators, tried in order.

Order: snapshot ref (if given), role+name, then `alts` as written (test id,
label/text, CSS). Each alt is a Playwright selector string, e.g.
`[data-testid=search]`, `text=Add to cart`, `role=button[name="Buy"]`,
`input[name=q]`, or `ref=e12`.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass

from playwright.async_api import Locator, Page
from pydantic import BaseModel, ConfigDict, Field

from site_learner.browser.errors import LocatorNotFoundError

REF_ATTR = "data-sl-ref"
_REGEX_NAME = re.compile(r"^/(.*)/([a-z]*)$")


def ref_selector(ref: str) -> str:
    return f'[{REF_ATTR}="{ref}"]'


def _name_matcher(name: str) -> str | re.Pattern[str]:
    """'/add to cart/i' becomes a regex; anything else matches exactly."""
    m = _REGEX_NAME.match(name)
    if not m:
        return name
    flags = re.IGNORECASE if "i" in m.group(2) else 0
    return re.compile(m.group(1), flags)


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str | None = None
    name: str | None = None
    alts: list[str] = Field(default_factory=list)
    ref: str | None = None

    def describe(self) -> str:
        head = f"{self.role or '?'} {self.name!r}" if self.name else (self.role or "")
        return " | ".join(x for x in [head, *self.alts] if x)

    def candidates(self, page: Page) -> list[tuple[str, Locator]]:
        out: list[tuple[str, Locator]] = []
        if self.ref:
            out.append((f"ref={self.ref}", page.locator(ref_selector(self.ref))))
        if self.role:
            if self.name is not None:
                matcher = _name_matcher(self.name)
                loc = page.get_by_role(self.role, name=matcher, exact=isinstance(matcher, str))  # type: ignore[arg-type]
            else:
                loc = page.get_by_role(self.role)  # type: ignore[arg-type]
            out.append((f"role={self.role}[name={self.name!r}]", loc))
        for alt in self.alts:
            sel = ref_selector(alt[4:]) if alt.startswith("ref=") else alt
            out.append((alt, page.locator(sel)))
        return out


@dataclass
class Resolved:
    locator: Locator
    used: str  # which locator matched
    index: int  # its position in the candidate list (0 = primary)


async def _first_usable(loc: Locator) -> Locator | None:
    """First visible match; else the first match at all (Lightpanda has no layout)."""
    n = await loc.count()
    if n == 0:
        return None
    for i in range(min(n, 5)):
        if await loc.nth(i).is_visible():
            return loc.nth(i)
    return loc.first


async def resolve(page: Page, target: Target, timeout_ms: float = 5000) -> Resolved:
    """Try every locator in order until one matches, polling up to timeout_ms."""
    cands = target.candidates(page)
    if not cands:
        raise LocatorNotFoundError("target has no locators")
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        for i, (label, loc) in enumerate(cands):
            try:
                hit = await _first_usable(loc)
            except Exception:  # invalid selector for this engine: try the next one
                hit = None
            if hit is not None:
                return Resolved(hit, label, i)
        if time.monotonic() >= deadline:
            raise LocatorNotFoundError(f"no locator matched: {target.describe()}")
        await asyncio.sleep(0.1)
