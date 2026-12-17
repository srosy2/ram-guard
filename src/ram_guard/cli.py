"""Command line entry point."""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from ram_guard import __version__, config, i18n
from ram_guard.i18n import _

OVERRIDES = {
    "threshold": "ram_threshold",
    "swap_threshold": "swap_threshold",
    "psi_threshold": "psi_threshold",
    "interval": "interval",
    "snooze": "snooze",
}


def _ranged(key: str, kind):
    low, high = config.RANGES[key]

    def parse(text: str):
        try:
            value = kind(text)
        except ValueError:
            raise argparse.ArgumentTypeError(_("not a number: {value}").format(value=text)) from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(
                _("must be between {low} and {high}").format(low=low, high=high)
            )
        return value

    return parse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ram-guard",
        description=_(
            "Warns when memory runs low and lets you choose which applications to close. "
            "Without options: start the monitor (if needed) and show the list of applications."
        ),
    )
    parser.add_argument("--version", action="version", version=f"ram-guard {__version__}")
    actions = parser.add_argument_group(_("actions"))
    actions.add_argument("--list", action="store_true", help=_("print memory usage and the heaviest applications, close nothing"))
    actions.add_argument("--background", action="store_true", help=_("start the monitor without showing a window (used by autostart)"))
    actions.add_argument("--settings", action="store_true", help=_("open the settings window"))
    actions.add_argument("--install-autostart", action="store_true", help=_("start at login and start now; no root needed"))
    actions.add_argument("--uninstall", action="store_true", help=_("stop the monitor and remove autostart"))
    actions.add_argument("--purge", action="store_true", help=_("with --uninstall: also delete settings and log"))
    tuning = parser.add_argument_group(_("settings (for this run; add --save to keep them)"))
    tuning.add_argument("--threshold", type=_ranged("ram_threshold", float), metavar="PERCENT", help=_("warn when RAM use is above this, %% (50-99)"))
    tuning.add_argument("--swap-threshold", type=_ranged("swap_threshold", float), metavar="PERCENT", help=_("warn when swap use is above this, %% (10-100)"))
    tuning.add_argument("--psi-threshold", type=_ranged("psi_threshold", float), metavar="PERCENT", help=_("warn when memory pressure (PSI some avg10) is above this, %% (1-100)"))
    tuning.add_argument("--interval", type=_ranged("interval", int), metavar="SECONDS", help=_("how often to check (1-3600)"))
    tuning.add_argument("--snooze", type=_ranged("snooze", int), metavar="SECONDS", help=_("how long “Later” hides the warning (0-86400)"))
    tuning.add_argument("--save", action="store_true", help=_("write the given settings to {path}").format(path=config.config_path()))
    return parser


def apply_overrides(settings: config.Settings, args: argparse.Namespace) -> bool:
    changed = False
    for arg, key in OVERRIDES.items():
        value = getattr(args, arg)
        if value is None:
            continue
        setattr(settings, key, value)
        if key == "swap_threshold":
            settings.swap_enabled = True
        if key == "psi_threshold":
            settings.psi_enabled = True
        changed = True
    return changed


def print_list(settings: config.Settings) -> None:
    from ram_guard import memory
    from ram_guard.apps import collect_apps

    snap = memory.snapshot()
    reasons = memory.alert_reasons(snap, settings)
    print(memory.summary(snap))
    if snap.psi_some_avg10 is not None:
        print(_("Memory pressure (PSI some avg10): {value:.1f}%").format(value=snap.psi_some_avg10))
    print(_("Warning: {reasons}").format(reasons="; ".join(reasons)) if reasons else _("Status: OK"))
    print()
    apps = collect_apps()
    width = max([len(app.name) for app in apps] + [len(_("Application"))])
    print(f"{_('Application'):<{width}}  {_('Processes'):>9}  {_('Memory'):>9}")
    for app in apps:
        print(f"{app.name:<{width}}  {len(app.pids):>9}  {memory.format_bytes(app.memory):>9}")


def _gui_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk  # noqa: F401
    except (ImportError, ValueError):
        return False
    return True


def _need_gui() -> None:
    if not _gui_available():
        print(
            _("GTK 3 for Python is missing. Install it: sudo apt install python3-gi gir1.2-gtk-3.0, "
              "and install ram-guard with: pipx install --system-site-packages ram-guard"),
            file=sys.stderr,
        )
        sys.exit(2)


def main(argv: Optional[List[str]] = None) -> None:
    settings = config.load()
    i18n.setup(settings.language)
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.purge and not args.uninstall:
        parser.error(_("--purge works only together with --uninstall"))
    changed = apply_overrides(settings, args)

    if args.list:
        print_list(settings)
        return

    if args.uninstall:
        from ram_guard import autostart

        removed = autostart.uninstall(purge=args.purge)
        print(_("RAM Guard stopped and removed from autostart."))
        for path in removed:
            print(_("Removed: {path}").format(path=path))
        print(_("To remove the program itself: pipx uninstall ram-guard"))
        return

    if args.save:
        path = config.save(settings)
        print(_("Settings saved to {path}").format(path=path))
        if _gui_available():
            from ram_guard.app import remote_action

            if remote_action("reload"):
                print(_("The running monitor picked up the new settings."))
        if not (args.install_autostart or args.background or args.settings):
            return

    if args.install_autostart:
        from ram_guard import autostart

        _need_gui()
        for path in autostart.install():
            print(_("Written: {path}").format(path=path))
        from ram_guard.app import is_running

        autostart.stop(legacy_only=True)
        if is_running():
            print(_("RAM Guard is already running."))
            return
        pid = autostart.start_background()
        if pid is None:
            print(_("No graphical session found; RAM Guard will start at next login."))
        else:
            print(_("RAM Guard started in the background (pid {pid}).").format(pid=pid))
        print(_("Check it with: ram-guard --list"))
        return

    _need_gui()
    from ram_guard.app import is_running, remote_action, run

    if is_running():
        if not args.background:
            remote_action("settings" if args.settings else None)
        if changed and not args.save:
            print(_("RAM Guard is already running; options apply only with --save."), file=sys.stderr)
        return
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        print(_("No graphical session (DISPLAY/WAYLAND_DISPLAY is not set)."), file=sys.stderr)
        sys.exit(1)
    sys.exit(run(settings, background=args.background, open_settings=args.settings))
