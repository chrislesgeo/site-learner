"""Post-condition checks (SPEC §6.2): page type + assertions, independent of the executor.

`verify` only looks at the page through helpers. It never trusts what the
executor believes happened. It polls until everything holds or the timeout
passes, since sites render after `load` (ISSUES #3).
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

from brain.exec.params import Unbound, fill, fill_obj, fill_regex
from brain.skills.schema import Assertion, Post, Site, dump


class HelperDriver(Protocol):
    async def helper(self, name: str, **args: Any) -> dict[str, Any]: ...


def site_args(site: Site) -> dict[str, Any]:
    """The part of site.json the page helpers need (pageState's `site` arg)."""
    d = dump(site)
    return {k: d[k] for k in ("page_types", "logged_in_marker", "challenge_markers", "hazards")}


def final_hazards(site: Site) -> list[dict[str, Any]]:
    return [dump(h.target) for h in site.hazards if h.kind == "final_button"]  # type: ignore[union-attr]


def relative_url(url: str) -> str:
    u = urlsplit(url)
    return (u.path or "/") + (f"?{u.query}" if u.query else "") + (f"#{u.fragment}" if u.fragment else "")


@dataclass
class VerifyResult:
    ok: bool
    page_type: str | None
    url: str
    failures: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)


async def _visible_count(driver: HelperDriver, target: dict[str, Any]) -> int:
    """Visible matches of the first locator that has any."""
    r = await driver.helper("resolve", target=target)
    for loc in r["locators"]:
        if loc["visible_count"]:
            return loc["visible_count"]
    return 0


async def check_assertion(driver: HelperDriver, a: Assertion, values: Mapping[str, str], url: str) -> str | None:
    """None if it holds, else why not. Raises Unbound if it mentions an unset param."""
    if a.min_count is not None:
        sel = fill(a.min_count.selector, values)
        n = await _visible_count(driver, {"alts": [sel]})
        return None if n >= a.min_count.n else f"min_count {sel!r}: {n} < {a.min_count.n}"
    if a.exists is not None:
        target = fill_obj(dump(a.exists), values)
        return None if await _visible_count(driver, target) else f"exists {target}: not found"
    if a.url_matches is not None:
        pat = fill_regex(a.url_matches, values)
        return None if re.search(pat, relative_url(url)) else f"url_matches {pat!r}: {relative_url(url)!r}"
    if a.text_present is not None:
        text = fill(a.text_present, values)
        n = await _visible_count(driver, {"alts": [f"text={text}"]})
        return None if n else f"text_present {text!r}: not on the page"
    raise ValueError("empty assertion")


async def verify(
    driver: HelperDriver,
    site: Site,
    post: Post,
    values: Mapping[str, str],
    *,
    timeout_s: float = 6.0,
    poll_s: float = 0.2,
) -> VerifyResult:
    deadline = time.monotonic() + timeout_s
    sargs = site_args(site)
    while True:
        state = await driver.helper("pageState", site=sargs)
        failures: list[str] = []
        skipped: list[str] = []
        if state["page_type"] != post.page_type:
            missing = state["missing_landmarks"].get(post.page_type)
            why = f"missing landmarks {missing}" if missing else f"URL {state['path']!r} is not {post.page_type}"
            failures.append(f"page type is {state['page_type']!r}, want {post.page_type!r} ({why})")
        else:
            for a in post.assert_:
                try:
                    why = await check_assertion(driver, a, values, state["url"])
                except Unbound as e:
                    skipped.append(f"{dump(a)} (param {e.args[0]} not given)")
                    continue
                if why:
                    failures.append(why)
        done = not failures or state.get("challenge") or time.monotonic() >= deadline
        if done:
            return VerifyResult(not failures, state["page_type"], state["url"], failures, skipped, state)
        await asyncio.sleep(poll_s)
