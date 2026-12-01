from typer.testing import CliRunner

from site_learner.cli import app

runner = CliRunner()


def test_config_command() -> None:
    r = runner.invoke(app, ["config"])
    assert r.exit_code == 0
    assert "claude-haiku-5-5" in r.output


def test_explore_refuses_unlisted_domain() -> None:
    r = runner.invoke(app, ["explore", "example.com"])
    assert r.exit_code == 2
    assert "not in config/allowlist.yaml" in r.output


def test_stubs_say_not_implemented() -> None:
    for args in (["explore", "127.0.0.1", "--budget", "5"], ["validate", "127.0.0.1"], ["report", "127.0.0.1"]):
        r = runner.invoke(app, args)
        assert r.exit_code == 1, args
        assert "not implemented yet" in r.output
