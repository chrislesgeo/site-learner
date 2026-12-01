"""Load config/*.yaml into typed models."""

from __future__ import annotations

import os
from functools import cached_property
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field

Role = Literal["builder", "runner", "judge"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- allowlist -------------------------------------------------------------


class AllowedDomain(_Strict):
    domain: str
    reason: str
    fixture: bool = False


class Allowlist(_Strict):
    domains: list[AllowedDomain] = Field(default_factory=list)

    def is_allowed(self, url_or_host: str) -> bool:
        """True if the host (or a parent domain of it) is on the allowlist."""
        host = urlsplit(url_or_host).hostname if "://" in url_or_host else url_or_host
        host = (host or "").lower().rstrip(".")
        for entry in self.domains:
            d = entry.domain.lower()
            if host == d or host.endswith("." + d):
                return True
        return False


# ---- models ----------------------------------------------------------------


class RoleConfig(_Strict):
    model: str
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    fallbacks: Literal["default"] | None = None


class Price(_Strict):
    """USD per million tokens."""

    input: float
    output: float
    cache_write: float = 0.0
    cache_read: float = 0.0


class ModelsConfig(_Strict):
    roles: dict[Role, RoleConfig]
    prices: dict[str, Price]

    def model_for(self, role: Role) -> str:
        return self.roles[role].model

    def price_for(self, model: str) -> Price:
        try:
            return self.prices[model]
        except KeyError:
            raise KeyError(f"no price for model {model!r} in config/models.yaml") from None


# ---- politeness ------------------------------------------------------------


class PolitenessRules(_Strict):
    min_interval_s: float = 2.0
    max_pages_per_run: int = 60
    backoff_initial_s: float = 5.0
    backoff_max_s: float = 120.0
    max_retries: int = 3
    respect_robots: bool = True


class PolitenessConfig(_Strict):
    defaults: PolitenessRules = Field(default_factory=PolitenessRules)
    per_domain: dict[str, dict[str, float | int | bool]] = Field(default_factory=dict)

    def for_domain(self, domain: str) -> PolitenessRules:
        override = self.per_domain.get(domain, {})
        return self.defaults.model_copy(update=override)


# ---- loader ----------------------------------------------------------------


def project_root() -> Path:
    """$SITE_LEARNER_HOME, else the nearest parent with pyproject.toml + config/."""
    env = os.environ.get("SITE_LEARNER_HOME")
    if env:
        return Path(env).resolve()
    for start in (Path.cwd(), Path(__file__).resolve()):
        for p in (start, *start.parents):
            if (p / "pyproject.toml").is_file() and (p / "config").is_dir():
                return p
    raise FileNotFoundError("could not find the site-learner project root")


def _load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


class Settings:
    """All config for one project root. Files are read lazily."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or project_root()).resolve()
        self.config_dir = self.root / "config"

    @cached_property
    def allowlist(self) -> Allowlist:
        return Allowlist.model_validate(_load_yaml(self.config_dir / "allowlist.yaml"))

    @cached_property
    def models(self) -> ModelsConfig:
        return ModelsConfig.model_validate(_load_yaml(self.config_dir / "models.yaml"))

    @cached_property
    def politeness(self) -> PolitenessConfig:
        return PolitenessConfig.model_validate(_load_yaml(self.config_dir / "politeness.yaml"))

    @property
    def sites_dir(self) -> Path:
        return self.root / "sites"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def accounts_dir(self) -> Path:
        return self.root / "accounts"

    def load_env(self) -> None:
        """Load .env into os.environ (no override of values already set)."""
        from dotenv import load_dotenv

        load_dotenv(self.root / ".env", override=False)
