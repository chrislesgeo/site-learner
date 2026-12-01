from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path

import pytest

from fixtures.server import FixtureSite, serve_site
from site_learner.config import Settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(ROOT)


@pytest.fixture
def fixture_site() -> Iterator[Callable[[str], FixtureSite]]:
    """Start fixture sites on demand: `shop = fixture_site("shop")`.

    Each test gets fresh servers (fresh counters), stopped at teardown.
    """
    with ExitStack() as stack:
        yield lambda name: stack.enter_context(serve_site(name))


@pytest.fixture
def shop(fixture_site: Callable[[str], FixtureSite]) -> FixtureSite:
    return fixture_site("shop")
