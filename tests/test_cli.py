import pytest

from ram_guard import cli, config


def parse(*argv):
    return cli.build_parser().parse_args(list(argv))


def test_threshold_override_enables_triggers():
    settings = config.Settings(swap_enabled=False, psi_enabled=False)
    args = parse("--threshold", "80", "--swap-threshold", "70", "--psi-threshold", "20")
    assert cli.apply_overrides(settings, args)
    assert settings.ram_threshold == 80
    assert settings.swap_enabled and settings.swap_threshold == 70
    assert settings.psi_enabled and settings.psi_threshold == 20


def test_no_overrides_means_no_change():
    settings = config.Settings()
    assert not cli.apply_overrides(settings, parse("--list"))
    assert settings == config.Settings()


@pytest.mark.parametrize("argv", [["--threshold", "30"], ["--threshold", "abc"], ["--interval", "0"]])
def test_out_of_range_values_are_rejected(argv, capsys):
    with pytest.raises(SystemExit):
        parse(*argv)
    assert "ram-guard: error" in capsys.readouterr().err


def test_purge_requires_uninstall(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--purge"])
    assert "--uninstall" in capsys.readouterr().err


def test_save_writes_config(capsys, monkeypatch):
    monkeypatch.setattr(cli, "_gui_available", lambda: False)
    cli.main(["--threshold", "77", "--save"])
    assert config.load().ram_threshold == 77
    assert "Settings saved" in capsys.readouterr().out


def test_version(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert capsys.readouterr().out.startswith("ram-guard ")
