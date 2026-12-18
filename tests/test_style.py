import pytest

from ram_guard import config

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "3.0")
    from ram_guard import style
except (ImportError, ValueError) as exc:  # no GTK 3 on this machine
    pytest.skip(f"GTK 3 is not available: {exc}", allow_module_level=True)


@pytest.mark.parametrize("name", config.THEMES)
def test_theme_css_parses(name):
    theme = style.get(name)
    assert theme.name == name
    assert style.css_path(theme).is_file()
    style.load(theme)  # raises GLib.Error on a CSS syntax error


def test_unknown_theme_uses_default():
    assert style.get("neon").name == config.THEMES[0]
