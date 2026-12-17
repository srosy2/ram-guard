import os

from ram_guard import APP_ID, autostart


def test_install_writes_entries_and_removes_legacy(xdg):
    legacy_dir = xdg / "xdg_config_home" / "autostart"
    legacy_dir.mkdir()
    (legacy_dir / "ram-guard.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")

    written = autostart.install()

    assert autostart.autostart_path() in written
    assert not (legacy_dir / "ram-guard.desktop").exists()
    entry = open(autostart.autostart_path(), encoding="utf-8").read()
    assert "--background" in entry
    assert "X-GNOME-Autostart-enabled=true" in entry
    menu = open(autostart.application_path(), encoding="utf-8").read()
    assert "--background" not in menu
    assert os.path.basename(autostart.application_path()) == APP_ID + ".desktop"


def test_uninstall_purge(xdg, monkeypatch):
    monkeypatch.setattr(autostart, "stop", lambda legacy_only=False: [])
    autostart.install()
    os.makedirs(autostart.config_dir(), exist_ok=True)
    removed = autostart.uninstall(purge=True)
    assert autostart.autostart_path() in removed
    assert not os.path.exists(autostart.application_path())
    assert not os.path.exists(autostart.config_dir())
