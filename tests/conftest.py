import pytest


@pytest.fixture(autouse=True)
def xdg(tmp_path, monkeypatch):
    """Keep every test away from the real ~/.config, ~/.local and runtime dir."""
    for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
        path = tmp_path / name.lower()
        path.mkdir()
        monkeypatch.setenv(name, str(path))
    monkeypatch.setenv("LANGUAGE", "en")
    return tmp_path
