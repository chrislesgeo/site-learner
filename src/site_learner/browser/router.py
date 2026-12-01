"""Choose Lightpanda or Chromium for a site.

Render the home page plus up to 3 sample pages. If any page needs layout
(hover-only menus), use Chromium. Otherwise, if Lightpanda is reachable,
render the same pages there and compare visible-text recall against Chromium;
use Lightpanda if recall >= 0.9 on every page. The choice and its reason go
into profile.json (`engine`, `engine_reason`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from playwright.async_api import Page

from site_learner.browser.actions import Actions
from site_learner.browser.dom_js import HOVER_FEATURES_JS, PAGE_TEXT_JS
from site_learner.browser.guard import Guard
from site_learner.browser.politeness import Politeness
from site_learner.browser.session import BrowserSession, Engine, lightpanda_available

RECALL_THRESHOLD = 0.9
_WORD = re.compile(r"\w+", re.UNICODE)


@dataclass
class EngineChoice:
    engine: Engine
    reason: str
    recall: float | None = None
    layout_features: list[str] = field(default_factory=list)

    def profile_fields(self) -> dict[str, str]:
        return {"engine": self.engine, "engine_reason": self.reason}


def text_recall(reference: str, candidate: str) -> float:
    """Share of the reference's distinct words that also appear in the candidate."""
    ref = {w.lower() for w in _WORD.findall(reference)}
    if not ref:
        return 1.0
    cand = {w.lower() for w in _WORD.findall(candidate)}
    return len(ref & cand) / len(ref)


def decide(
    *, layout_features: list[str], lightpanda_up: bool, recall: float | None
) -> EngineChoice:
    """Pure decision. `recall` is the worst page's recall (None if not measured)."""
    if layout_features:
        shown = "; ".join(layout_features[:3])
        return EngineChoice("chromium", f"needs layout ({shown})", recall, layout_features)
    if not lightpanda_up:
        return EngineChoice("chromium", "lightpanda not available", recall, layout_features)
    if recall is None:
        return EngineChoice("chromium", "text recall not measured", recall, layout_features)
    if recall >= RECALL_THRESHOLD:
        return EngineChoice("lightpanda", f"text recall {recall:.2f} vs chromium", recall, layout_features)
    return EngineChoice("chromium", f"lightpanda text recall {recall:.2f} < {RECALL_THRESHOLD}", recall,
                        layout_features)


async def page_text(page: Page) -> str:
    return await page.evaluate(PAGE_TEXT_JS)


async def layout_features(page: Page) -> list[str]:
    return list(await page.evaluate(HOVER_FEATURES_JS))


async def _render_all(engine: Engine, urls: list[str], politeness: Politeness,
                      cdp_url: str | None) -> tuple[list[str], list[str]]:
    texts: list[str] = []
    features: list[str] = []
    async with BrowserSession(engine, politeness=politeness, cdp_url=cdp_url) as s:
        act = Actions(s.page, guard=Guard("explore"), politeness=politeness)
        for url in urls:
            await act.goto(url)
            texts.append(await page_text(s.page))
            if engine == "chromium":
                features += [f for f in await layout_features(s.page) if f not in features]
    return texts, features


async def choose_engine(
    home_url: str,
    sample_urls: list[str],
    *,
    politeness: Politeness,
    cdp_url: str | None = None,
    lightpanda_up: bool | None = None,
) -> EngineChoice:
    urls = [home_url, *sample_urls[:3]]
    chromium_texts, features = await _render_all("chromium", urls, politeness, cdp_url)
    up = lightpanda_available(cdp_url) if lightpanda_up is None else lightpanda_up
    if features or not up:
        return decide(layout_features=features, lightpanda_up=up, recall=None)
    lp_texts, _ = await _render_all("lightpanda", urls, politeness, cdp_url)
    recall = min(text_recall(c, l) for c, l in zip(chromium_texts, lp_texts, strict=True))
    return decide(layout_features=features, lightpanda_up=True, recall=recall)


def record_engine_choice(profile_path: Path, choice: EngineChoice) -> None:
    """Merge the choice into profile.json (creating it if needed)."""
    data = json.loads(profile_path.read_text(encoding="utf-8")) if profile_path.exists() else {}
    data.update(choice.profile_fields())
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
