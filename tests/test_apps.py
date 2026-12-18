import pytest

from ram_guard import apps
from ram_guard.apps import parse_cgroup, skipped_name, unescape_unit

USER = "/user.slice/user-1000.slice/user@1000.service"


@pytest.mark.parametrize(
    "unit, expected",
    [
        ("app.slice/app-gnome-com.google.Chrome-8484.scope", ("launch:8484", "com.google.Chrome")),
        ("app.slice/app-com.google.Chrome-8484.scope", ("launch:8484", "com.google.Chrome")),
        ("app.slice/gnome-launched-cursor.desktop-12345.scope", ("launch:12345", "cursor")),
        ("app.slice/app-gnome-org.gnome.Terminal-1234.scope", ("launch:1234", "org.gnome.Terminal")),
        (
            "app.slice/app-gnome-org.gnome.Nautilus-a1b2c3.scope",
            ("app-gnome-org.gnome.Nautilus-a1b2c3.scope", "org.gnome.Nautilus"),
        ),
        (
            "app.slice/snap.firefox.firefox-ba1ec2fe-0f3b-4a0b-9a3e-1e3c3f5b8a2d.scope",
            ("snap.firefox.firefox-ba1ec2fe-0f3b-4a0b-9a3e-1e3c3f5b8a2d.scope", "firefox_firefox"),
        ),
        (
            "app.slice/app-org.gnome.Terminal\\x2dserver@x.service",
            ("app-org.gnome.Terminal\\x2dserver@x.service", "org.gnome.Terminal-server"),
        ),
    ],
)
def test_application_scopes(unit, expected):
    assert parse_cgroup(f"{USER}/{unit}") == expected


@pytest.mark.parametrize(
    "unit",
    ["session.slice/org.gnome.Shell@x11.service", "init.scope", "app.slice/dbus.service"],
)
def test_session_services_are_skipped(unit):
    assert parse_cgroup(f"{USER}/{unit}")[0] == "skip"


@pytest.mark.parametrize("path", [None, "", "/user.slice/user-1000.slice/session-2.scope", "/system.slice/cron.service"])
def test_unknown_paths_group_by_name(path):
    assert parse_cgroup(path) == (None, None)


def test_unescape_unit():
    assert unescape_unit("org.gnome.Terminal\\x2dserver") == "org.gnome.Terminal-server"


def test_skipped_names():
    assert skipped_name("gnome-shell")
    assert skipped_name("gsd-power")
    assert skipped_name("gnome-keyring-daemon")
    assert not skipped_name("firefox")


def test_desktop_entry_reads_name_and_icon(xdg, monkeypatch):
    monkeypatch.setattr(apps, "_entry_cache", {})
    folder = xdg / "xdg_data_home" / "applications"
    folder.mkdir(parents=True)
    (folder / "org.example.Viewer.desktop").write_text(
        "[Desktop Entry]\nName=Viewer\nIcon=org.example.Viewer\nExec=viewer\n", encoding="utf-8"
    )
    assert apps.desktop_entry("org.example.Viewer") == ("Viewer", "org.example.Viewer")
    assert apps.desktop_name("org.example.Viewer") == "Viewer"
    assert apps.desktop_entry("org.example.Missing") == (None, None)
