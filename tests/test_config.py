from ram_guard import config


def test_defaults_when_file_is_missing(tmp_path):
    settings = config.load(str(tmp_path / "missing.ini"))
    assert settings == config.Settings()
    assert settings.ram_threshold == 90


def test_save_and_load_roundtrip(tmp_path):
    path = str(tmp_path / "config.ini")
    original = config.Settings(ram_threshold=75, swap_enabled=False, psi_threshold=30.5, interval=10)
    config.save(original, path)
    assert config.load(path) == original
    text = open(path, encoding="utf-8").read()
    assert "ram_threshold = 75\n" in text
    assert "psi_threshold = 30.5\n" in text


def test_invalid_values_fall_back_to_defaults(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text(
        "[general]\n"
        "ram_threshold = 120\n"
        "swap_threshold = lots\n"
        "swap_enabled = maybe\n"
        "interval = 0\n"
        "snooze = 600\n"
        "language = de\n",  # unknown keys from older versions are ignored
        encoding="utf-8",
    )
    settings = config.load(str(path))
    defaults = config.Settings()
    assert settings.ram_threshold == defaults.ram_threshold
    assert settings.swap_threshold == defaults.swap_threshold
    assert settings.swap_enabled == defaults.swap_enabled
    assert settings.interval == defaults.interval
    assert settings.snooze == 600


def test_theme_defaults_to_pressure_and_roundtrips(tmp_path):
    path = str(tmp_path / "config.ini")
    assert config.Settings().theme == "pressure"
    config.save(config.Settings(theme="calm"), path)
    assert config.load(path).theme == "calm"


def test_unknown_theme_falls_back(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text("[general]\ntheme = neon\n", encoding="utf-8")
    assert config.load(str(path)).theme == "pressure"


def test_default_path_follows_xdg(xdg):
    assert config.config_path().startswith(str(xdg / "xdg_config_home"))
