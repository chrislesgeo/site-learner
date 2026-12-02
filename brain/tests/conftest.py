from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest

from brain.config import Settings
from brain.fixtures.server import FixtureSite, serve_site

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(ROOT)


@pytest.fixture(scope="session")
def shared_dir() -> Path:
    return ROOT / "shared"


@pytest.fixture(scope="session")
def load_shared() -> Callable[[str], Any]:
    def _load(rel: str) -> Any:
        return json.loads((ROOT / "shared" / rel).read_text(encoding="utf-8"))

    return _load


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
