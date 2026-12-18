"""Window look: a CSS theme plus the few layout switches each theme needs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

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

_provider: Optional[Gtk.CssProvider] = None


def get(name: str) -> Theme:
    return THEMES.get(name, THEMES[config.THEMES[0]])


def css_path(theme: Theme) -> Path:
    return THEMES_DIR / f"{theme.name}.css"


def load(theme: Theme) -> Gtk.CssProvider:
    provider = Gtk.CssProvider()
    provider.load_from_path(str(css_path(theme)))
    return provider


def apply(theme: Theme) -> None:
    """Replace the current theme's CSS for the whole screen."""
    global _provider
    screen = Gdk.Screen.get_default()
    if screen is None:
        return
    provider = load(theme)
    if _provider is not None:
        Gtk.StyleContext.remove_provider_for_screen(screen, _provider)
    Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _provider = provider
