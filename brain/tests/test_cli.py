from typer.testing import CliRunner

from brain.cli import app

runner = CliRunner()


def test_config_command() -> None:
    r = runner.invoke(app, ["config"])
    assert r.exit_code == 0, r.output
    assert "claude-haiku-5-5" in r.output
    assert "retention" in r.output


def test_stubs_say_not_implemented() -> None:
    for args in (["serve", "--dev"], ["build-skill", "rec_1"], ["validate", "example-shop.test"],
                 ["report", "example-shop.test"]):
        r = runner.invoke(app, args)
        assert r.exit_code == 1, args
        assert "not implemented yet" in r.output


def test_fixtures_serve_rejects_unknown_site() -> None:
    r = runner.invoke(app, ["fixtures", "serve", "--site", "nope"])
    assert r.exit_code == 2
    assert "unknown fixture site" in r.output


def test_old_commands_are_gone() -> None:
    for cmd in ("explore", "login"):
        assert runner.invoke(app, [cmd, "x"]).exit_code != 0
