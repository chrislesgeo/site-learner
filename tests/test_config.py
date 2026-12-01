from site_learner.config import Settings


def test_allowlist(settings: Settings) -> None:
    al = settings.allowlist
    assert al.is_allowed("127.0.0.1")
    assert al.is_allowed("http://127.0.0.1:8123/search?q=x")
    assert al.is_allowed("http://localhost:9000/")
    assert not al.is_allowed("https://example.com/")
    assert not al.is_allowed("127.0.0.1.evil.com")
    assert not al.is_allowed("notlocalhost")


def test_models_builder_stronger_than_runner(settings: Settings) -> None:
    m = settings.models
    assert m.model_for("builder") == "claude-sonnet-5-5"
    assert m.model_for("runner") == "claude-haiku-5-5"
    assert m.model_for("builder") != m.model_for("runner")
    # every configured model has a price, and the builder costs more per token
    for role in ("builder", "runner", "judge"):
        m.price_for(m.model_for(role))
    assert m.price_for(m.model_for("builder")).output > m.price_for(m.model_for("runner")).output


def test_politeness_override(settings: Settings) -> None:
    p = settings.politeness
    assert p.for_domain("example.com").min_interval_s == 2.0
    local = p.for_domain("127.0.0.1")
    assert local.min_interval_s == 0.0
    assert local.max_pages_per_run == p.defaults.max_pages_per_run


def test_paths(settings: Settings) -> None:
    assert settings.sites_dir == settings.root / "sites"
    assert (settings.root / "pyproject.toml").is_file()
