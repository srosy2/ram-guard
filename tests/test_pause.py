import time

import pytest

from ram_guard import cli, pause


@pytest.mark.parametrize(
    "text, seconds",
    [("30", 1800), ("30m", 1800), ("1h", 3600), ("8h", 28800), ("2d", 172800), ("forever", -1), ("Off", -1)],
)
def test_parse_duration(text, seconds):
    assert pause.parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "0h", "1w", "abc", "-1h"])
def test_parse_duration_rejects(text):
    with pytest.raises(ValueError):
        pause.parse_duration(text)


def test_timed_pause_survives_reload_and_expires():
    until = pause.pause_for(3600)
    assert pause.load() == pytest.approx(until)
    assert pause.load(now=until + 1) == 0.0


def test_forever_and_resume():
    assert pause.pause_for(pause.FOREVER_SECONDS) == pause.FOREVER
    assert pause.load() == pause.FOREVER
    pause.resume()
    assert pause.load() == 0.0
    pause.resume()


def test_describe():
    now = time.mktime((2026, 12, 17, 12, 0, 0, 0, 0, -1))
    assert pause.describe(0, now) is None
    assert pause.describe(now - 1, now) is None
    assert pause.describe(now + 3600, now) == "Warnings paused until 13:00."
    assert "Dec 18" in pause.describe(now + 86400, now)
    assert "Don't warn again" in pause.describe(pause.FOREVER, now)


def test_cli_pause_and_resume(capsys, monkeypatch):
    monkeypatch.setattr(cli, "_gui_available", lambda: False)
    cli.main(["--pause", "forever"])
    assert pause.load() == pause.FOREVER
    assert "--resume" in capsys.readouterr().out
    cli.main(["--resume"])
    assert pause.load() == 0.0
    assert "Warnings are on." in capsys.readouterr().out


def test_cli_rejects_bad_duration(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--pause", "soon"])
    assert "not a duration" in capsys.readouterr().err
