"""Window look: a CSS theme plus the few layout switches each theme needs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from ram_guard import config  # noqa: E402

THEMES_DIR = Path(__file__).parent / "themes"


@dataclass(frozen=True)
class Theme:
    name: str
    label: str
    meters: bool = False  # RAM and swap bars in the header
    preview: bool = False  # the RAM bar shows what the ticked apps would free
    share: bool = False  # a bar column with each app's share of RAM
    caps: bool = False  # column titles in capitals


THEMES = {
    "pressure": Theme("pressure", "Pressure (amber)", meters=True, preview=True, caps=True),
    "gauge": Theme("gauge", "Gauge (dashboard)", meters=True, share=True),
    "calm": Theme("calm", "Calm (system colors)"),
}
assert tuple(THEMES) == config.THEMES

_installed = False


def get(name: str) -> Theme:
    return THEMES.get(name, THEMES[config.THEMES[0]])


def css_path(theme: Theme) -> Path:
    return THEMES_DIR / f"{theme.name}.css"


def load(theme: Theme) -> Gtk.CssProvider:
    provider = Gtk.CssProvider()
    provider.load_from_path(str(css_path(theme)))
    return provider


def install() -> None:
    """Load every theme once. Rules are scoped by `.theme-<name>` and colors are
    prefixed with the theme name, so switching a theme is only a style class change."""
    global _installed
    screen = Gdk.Screen.get_default()
    if _installed or screen is None:
        return
    for theme in THEMES.values():
        Gtk.StyleContext.add_provider_for_screen(screen, load(theme), Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _installed = True


def set_class(widget: Gtk.Widget, theme: Theme) -> None:
    context = widget.get_style_context()
    for name in THEMES:
        if name != theme.name:
            context.remove_class(f"theme-{name}")
    context.add_class(f"theme-{theme.name}")
