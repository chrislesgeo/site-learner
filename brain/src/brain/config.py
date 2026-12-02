"""Load config/*.yaml into typed models.

The repo root holds `config/`, `shared/`, `sites/` and `fixtures/`; the brain
package lives in `brain/`. `project_root()` finds the repo root from either.
"""

from __future__ import annotations

import os
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

Role = Literal["builder", "runner", "judge"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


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


# ---- politeness (CLAUDE.md hard rule 7) ------------------------------------


class PolitenessRules(_Strict):
    min_interval_s: float = Field(2.0, ge=0)
    max_pages_per_run: int = Field(30, ge=1)
    backoff_initial_s: float = 5.0
    backoff_max_s: float = 120.0
    max_retries: int = 3


class PolitenessConfig(_Strict):
    defaults: PolitenessRules = Field(default_factory=PolitenessRules)

    def for_site(self, overrides: dict[str, Any] | None = None) -> PolitenessRules:
        """Defaults, overridden by a site's `politeness` block from site.json."""
        return PolitenessRules.model_validate({**self.defaults.model_dump(), **(overrides or {})})


# ---- retention (CLAUDE.md hard rule 9) -------------------------------------


class RetentionConfig(_Strict):
    raw_runs_days: int = Field(7, ge=1)
    recordings_days: int = Field(30, ge=1)


# ---- loader ----------------------------------------------------------------


def _is_root(p: Path) -> bool:
    return (p / "config" / "models.yaml").is_file() and (p / "shared").is_dir()


def project_root() -> Path:
    """$SITE_LEARNER_HOME, else the nearest parent holding config/models.yaml and shared/."""
    env = os.environ.get("SITE_LEARNER_HOME")
    if env:
        return Path(env).resolve()
    for start in (Path.cwd(), Path(__file__).resolve()):
        for p in (start, *start.parents):
            if _is_root(p):
                return p
    raise FileNotFoundError("could not find the site-learner repo root (config/models.yaml + shared/)")


def _load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


class Settings:
    """All config for one repo root. Files are read lazily."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or project_root()).resolve()
        self.config_dir = self.root / "config"

    @cached_property
    def models(self) -> ModelsConfig:
        return ModelsConfig.model_validate(_load_yaml(self.config_dir / "models.yaml"))

    @cached_property
    def politeness(self) -> PolitenessConfig:
        return PolitenessConfig.model_validate(_load_yaml(self.config_dir / "politeness.yaml"))

    @cached_property
    def retention(self) -> RetentionConfig:
        return RetentionConfig.model_validate(_load_yaml(self.config_dir / "retention.yaml"))

    @property
    def shared_dir(self) -> Path:
        return self.root / "shared"

    @property
    def relay_allowlist(self) -> Path:
        return self.shared_dir / "relay-allowlist.json"

    @property
    def helpers_bundle(self) -> Path:
        """Page helpers, built by `pnpm -r build` (copied into the extension by its build)."""
        return self.root / "shared" / "page-helpers" / "dist" / "page-helpers.js"

    @property
    def sites_dir(self) -> Path:
        return self.root / "sites"

    @property
    def fixtures_dir(self) -> Path:
        return self.root / "fixtures" / "sites"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    @property
    def recordings_dir(self) -> Path:
        return self.root / "recordings"

    @property
    def accounts_dir(self) -> Path:
        return self.root / "accounts"

    def load_env(self) -> None:
        """Load .env into os.environ (no override of values already set)."""
        from dotenv import load_dotenv

        load_dotenv(self.root / ".env", override=False)
