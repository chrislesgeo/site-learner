import pytest
from pydantic import ValidationError

from brain.config import Settings


def test_models_builder_stronger_than_runner(settings: Settings) -> None:
    m = settings.models
    assert m.model_for("builder") == "claude-sonnet-5-5"
    assert m.model_for("runner") == "claude-haiku-5-5"
    assert m.model_for("builder") != m.model_for("runner")
    # every configured model has a price, and the builder costs more per token
    for role in ("builder", "runner", "judge"):
        m.price_for(m.model_for(role))
    assert m.price_for(m.model_for("builder")).output > m.price_for(m.model_for("runner")).output


def test_politeness_defaults_are_human_pace(settings: Settings) -> None:
    p = settings.politeness.defaults
    assert p.min_interval_s >= 2.0  # CLAUDE.md hard rule 7
    assert p.max_pages_per_run <= 30


def test_politeness_site_override(settings: Settings) -> None:
    p = settings.politeness
    local = p.for_site({"min_interval_s": 0.0})
    assert local.min_interval_s == 0.0
    assert local.max_pages_per_run == p.defaults.max_pages_per_run
    assert p.for_site(None) == p.defaults
    with pytest.raises(ValidationError):
        p.for_site({"min_interval_s": -1})


def test_retention_default(settings: Settings) -> None:
    assert settings.retention.raw_runs_days == 7


def test_paths(settings: Settings) -> None:
    assert settings.sites_dir == settings.root / "sites"
    assert (settings.shared_dir / "skill.schema.json").is_file()
    assert settings.fixtures_dir.is_dir()
    assert (settings.root / "brain" / "pyproject.toml").is_file()
