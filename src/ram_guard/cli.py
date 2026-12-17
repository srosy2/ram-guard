"""Command line entry point."""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from ram_guard import __version__, config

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
            raise argparse.ArgumentTypeError("not a number: {value}".format(value=text)) from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(
                "must be between {low} and {high}".format(low=low, high=high)
            )
        return value

    return parse


def _duration(text: str) -> int:
    from ram_guard.pause import parse_duration

    try:
        return parse_duration(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"not a duration: {text} (examples: 30m, 1h, 2d, forever)"
        ) from None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ram-guard",
        description=(
            "Warns when memory runs low and lets you choose which applications to close. "
            "Without options: start the monitor (if needed) and show the list of applications."
        ),
    )
    parser.add_argument("--version", action="version", version=f"ram-guard {__version__}")
    actions = parser.add_argument_group("actions")
    actions.add_argument("--list", action="store_true", help="print memory usage and the heaviest applications, close nothing")
    actions.add_argument("--background", action="store_true", help="start the monitor without showing a window (used by autostart)")
    actions.add_argument("--settings", action="store_true", help="open the settings window")
    actions.add_argument("--install-autostart", action="store_true", help="start at login and start now; no root needed")
    actions.add_argument(
        "--pause",
        type=_duration,
        metavar="DURATION",
        help="stop warning for a while: 30m, 1h, 8h, 2d; or 'forever' (until --resume)",
    )
    actions.add_argument("--resume", action="store_true", help="turn warnings back on after --pause")
    actions.add_argument("--uninstall", action="store_true", help="stop the monitor and remove autostart")
    actions.add_argument("--purge", action="store_true", help="with --uninstall: also delete settings and log")
    tuning = parser.add_argument_group("settings (for this run; add --save to keep them)")
    tuning.add_argument("--threshold", type=_ranged("ram_threshold", float), metavar="PERCENT", help="warn when RAM use is above this, %% (50-99)")
    tuning.add_argument("--swap-threshold", type=_ranged("swap_threshold", float), metavar="PERCENT", help="warn when swap use is above this, %% (10-100)")
    tuning.add_argument("--psi-threshold", type=_ranged("psi_threshold", float), metavar="PERCENT", help="warn when memory pressure (PSI some avg10) is above this, %% (1-100)")
    tuning.add_argument("--interval", type=_ranged("interval", int), metavar="SECONDS", help="how often to check (1-3600)")
    tuning.add_argument("--snooze", type=_ranged("snooze", int), metavar="SECONDS", help="how long “Later” hides the warning (0-86400)")
    tuning.add_argument("--save", action="store_true", help="write the given settings to {path}".format(path=config.config_path()))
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
        print("Memory pressure (PSI some avg10): {value:.1f}%".format(value=snap.psi_some_avg10))
    print("Warning: {reasons}".format(reasons="; ".join(reasons)) if reasons else "Status: OK")
    from ram_guard import pause

    paused = pause.describe(pause.load())
    if paused:
        print(paused + " Turn them back on with: ram-guard --resume")
    for hint in swap_hints(snap):
        print(hint)
    print()
    apps = collect_apps()
    width = max([len(app.name) for app in apps] + [len("Application")])
    print(f"{'Application':<{width}}  {'Processes':>9}  {'Memory':>9}  {'Swap':>9}")
    for app in apps:
        swapped = memory.format_bytes(app.swap) if app.swap >= 1024 ** 2 else "-"
        print(f"{app.name:<{width}}  {len(app.pids):>9}  {memory.format_bytes(app.memory):>9}  {swapped:>9}")


def change_pause(seconds: Optional[int]) -> None:
    """Pause (seconds, or FOREVER_SECONDS) or resume (None) warnings and tell the running monitor."""
    from ram_guard import pause

    if seconds is None:
        pause.resume()
        print("Warnings are on.")
    else:
        print(pause.describe(pause.pause_for(seconds)))
        if seconds == pause.FOREVER_SECONDS:
            print("Turn them back on with: ram-guard --resume")
    if _gui_available():
        from ram_guard.app import remote_action

        remote_action("reload")


def swap_hints(snap) -> List[str]:
    from ram_guard import swap
    from ram_guard.memory import format_bytes

    if not snap.swap_total or snap.swap_used == 0:
        return []
    free = swap.plan(swap_used=snap.swap_used)
    if free.possible:
        hints = [f"To move swap back to RAM: {swap.manual_command()}"]
    else:
        hints = [
            f"To free swap, first close apps to free {format_bytes(free.shortfall)} more RAM, "
            f"then run: {swap.manual_command()}"
        ]
    advice = swap.advice(snap.swap_total, snap.swap_percent)
    if advice:
        hints.append(advice)
    return hints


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
            "GTK 3 for Python is missing. Install it: sudo apt install python3-gi gir1.2-gtk-3.0, "
            "and install ram-guard with: pipx install --system-site-packages ram-guard",
            file=sys.stderr,
        )
        sys.exit(2)


def main(argv: Optional[List[str]] = None) -> None:
    settings = config.load()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.purge and not args.uninstall:
        parser.error("--purge works only together with --uninstall")
    if args.pause is not None and args.resume:
        parser.error("use either --pause or --resume")
    changed = apply_overrides(settings, args)

    if args.pause is not None or args.resume:
        change_pause(args.pause)
        return

    if args.list:
        print_list(settings)
        return

    if args.uninstall:
        from ram_guard import autostart

        removed = autostart.uninstall(purge=args.purge)
        print("RAM Guard stopped and removed from autostart.")
        for path in removed:
            print("Removed: {path}".format(path=path))
        print("To remove the program itself: pipx uninstall ram-guard")
        return

    if args.save:
        path = config.save(settings)
        print("Settings saved to {path}".format(path=path))
        if _gui_available():
            from ram_guard.app import remote_action

            if remote_action("reload"):
                print("The running monitor picked up the new settings.")
        if not (args.install_autostart or args.background or args.settings):
            return

    if args.install_autostart:
        from ram_guard import autostart

        _need_gui()
        for path in autostart.install():
            print("Written: {path}".format(path=path))
        from ram_guard.app import is_running

        autostart.stop(legacy_only=True)
        if is_running():
            print("RAM Guard is already running.")
            return
        pid = autostart.start_background()
        if pid is None:
            print("No graphical session found; RAM Guard will start at next login.")
        else:
            print("RAM Guard started in the background (pid {pid}).".format(pid=pid))
        print("Check it with: ram-guard --list")
        return

    _need_gui()
    from ram_guard.app import is_running, remote_action, run

    if is_running():
        if not args.background:
            remote_action("settings" if args.settings else None)
        if changed and not args.save:
            print("RAM Guard is already running; options apply only with --save.", file=sys.stderr)
        return
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        print("No graphical session (DISPLAY/WAYLAND_DISPLAY is not set).", file=sys.stderr)
        sys.exit(1)
    sys.exit(run(settings, background=args.background, open_settings=args.settings))
