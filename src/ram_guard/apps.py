"""User applications grouped by the systemd scope GNOME launches them in."""

from __future__ import annotations

import configparser
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import psutil

APP_LIMIT = 15

SKIP_NAMES = {
    "gnome-shell",
    "Xorg",
    "Xorg.bin",
    "Xwayland",
    "systemd",
    "dbus-daemon",
    "dbus-broker",
    "pulseaudio",
    "pipewire",
    "pipewire-pulse",
    "wireplumber",
    "gdm-x-session",
    "gdm-wayland-session",
    "gnome-keyring-daemon",
    "ssh-agent",
    "gpg-agent",
    "ram-guard",
}
SKIP_PREFIXES = ("gnome-session", "gsd-", "at-spi", "ibus-")


@dataclass
class App:
    key: str
    name: str
    pids: List[int] = field(default_factory=list)
    memory: int = 0
    swap: int = 0
    icon: str = ""  # icon name or path from the .desktop file


def unescape_unit(text: str) -> str:
    r"""Undo systemd unit-name escaping (``\x2d`` -> ``-``)."""
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)


def read_cgroup(pid: int) -> Optional[str]:
    """systemd cgroup path of a process (unified or legacy name=systemd hierarchy)."""
    try:
        with open(f"/proc/{pid}/cgroup", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    unified = legacy = None
    for line in lines:
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        if parts[0] == "0" and parts[1] == "":
            unified = parts[2]
        elif parts[1] == "name=systemd":
            legacy = parts[2]
    if unified and unified != "/":
        return unified
    return legacy


def _launch_key(unit: str, suffix: str) -> str:
    """Scopes ending in the same launcher PID belong to one launch (e.g. Chrome's own scope)."""
    return "launch:" + suffix if suffix.isdigit() else unit


def parse_cgroup(path: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Return (group key, desktop app id) for a cgroup path.

    Key is None when the process should be grouped by name instead.
    App id is None when the unit does not name an application.
    Key "skip" means a session or background service, not a user app.
    """
    if not path:
        return None, None
    if "/session.slice/" in path:
        return "skip", None
    unit = path.rstrip("/").rsplit("/", 1)[-1]
    if "/user@" not in path and not unit.startswith(("app-", "gnome-launched-")):
        return None, None

    if unit.startswith("gnome-launched-") and unit.endswith(".scope"):
        # GNOME 3.x: gnome-launched-google-chrome.desktop-8484.scope
        body, _sep, suffix = unit[len("gnome-launched-"):-len(".scope")].rpartition("-")
        app_id = unescape_unit(body)
        if app_id.endswith(".desktop"):
            app_id = app_id[: -len(".desktop")]
        return _launch_key(unit, suffix), app_id

    if unit.startswith("app-") and unit.endswith(".scope"):
        # GNOME 40+: app-<launcher>-<escaped app id>-<random>.scope;
        # apps that create their own scope: app-<app id>-<pid>.scope
        parts = unit[: -len(".scope")].split("-")
        if len(parts) >= 4:
            return _launch_key(unit, parts[-1]), unescape_unit("-".join(parts[2:-1]))
        if len(parts) == 3:
            return _launch_key(unit, parts[-1]), unescape_unit(parts[1])
        return unit, None

    if unit.startswith("snap.") and unit.endswith(".scope"):
        # snap.<snap>.<app>-<uuid>.scope; desktop file is <snap>_<app>.desktop
        body = unit[len("snap."): -len(".scope")]
        snap, _dot, rest = body.partition(".")
        app = re.sub(r"-[0-9a-f]{8}-[0-9a-f-]+$", "", rest)
        return unit, f"{snap}_{app}" if app else snap

    if unit == "init.scope":
        return "skip", None

    if unit.startswith("app-") and unit.endswith(".service"):
        # app-<launcher>-<escaped app id>@<random>.service or ...-autostart.service
        body = unit[len("app-"): -len(".service")].split("@", 1)[0]
        if body.endswith("-autostart"):
            body = body[: -len("-autostart")]
        parts = body.split("-")
        app_id = "-".join(parts[1:]) if len(parts) >= 2 else parts[0]
        return unit, unescape_unit(app_id)

    if unit.endswith(".service"):
        return "skip", None
    if unit.endswith(".scope"):
        return unit, None
    return None, None


def _application_dirs() -> List[str]:
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    data_dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    extra = ["/var/lib/snapd/desktop", "/var/lib/flatpak/exports/share"]
    return [os.path.join(d, "applications") for d in [data_home, *data_dirs, *extra] if d]


_entry_cache: Dict[str, Tuple[Optional[str], Optional[str]]] = {}


def desktop_entry(app_id: str) -> Tuple[Optional[str], Optional[str]]:
    """(`Name=`, `Icon=`) from the application's .desktop file, if one is installed."""
    if app_id in _entry_cache:
        return _entry_cache[app_id]
    name = icon = None
    for directory in _application_dirs():
        path = os.path.join(directory, app_id + ".desktop")
        if not os.path.isfile(path):
            continue
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            parser.read(path, encoding="utf-8")
            name = parser.get("Desktop Entry", "Name", fallback=None)
            icon = parser.get("Desktop Entry", "Icon", fallback=None)
        except (configparser.Error, UnicodeDecodeError):
            name = icon = None
        if name:
            break
    _entry_cache[app_id] = (name, icon)
    return name, icon


def desktop_name(app_id: str) -> Optional[str]:
    return desktop_entry(app_id)[0]


def _is_self(pid: int, name: str, proc: psutil.Process) -> bool:
    if pid == os.getpid():
        return True
    if not name.startswith("python"):
        return False
    try:
        cmdline = proc.cmdline()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    return any("ram_guard" in part or part.endswith("ram-guard") for part in cmdline)


def skipped_name(name: str) -> bool:
    return name in SKIP_NAMES or name.startswith(SKIP_PREFIXES)


def _pss(pid: int, fallback: int) -> int:
    try:
        info = psutil.Process(pid).memory_full_info()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return fallback
    return getattr(info, "pss", fallback) or fallback


def vm_swap(pid: int, proc_root: str = "/proc") -> int:
    """Bytes of this process that are in swap (VmSwap), 0 if unknown."""
    try:
        with open(f"{proc_root}/{pid}/status", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.startswith("VmSwap:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def collect_apps(limit: int = APP_LIMIT, use_pss: bool = True) -> List[App]:
    """The current user's heaviest applications, largest first."""
    uid = os.getuid()
    groups: Dict[str, App] = {}
    rss_by_pid: Dict[int, int] = {}
    top_proc: Dict[str, Tuple[int, str]] = {}
    fallback_label: Dict[str, str] = {}
    for proc in psutil.process_iter(["pid", "name", "uids", "memory_info"]):
        info = proc.info
        uids = info.get("uids")
        mem = info.get("memory_info")
        name = info.get("name") or ""
        pid = info.get("pid")
        if uids is None or mem is None or not name or pid is None:
            continue
        if uids.real != uid or skipped_name(name) or _is_self(pid, name, proc):
            continue
        key, app_id = parse_cgroup(read_cgroup(pid))
        if key == "skip":
            continue
        if key is None:
            key = "name:" + name
        group = groups.get(key)
        if group is None:
            group = App(key=key, name="")
            groups[key] = group
        if app_id and not group.name:
            name, icon = desktop_entry(app_id)
            group.name = name or ""
            group.icon = icon or group.icon
        if app_id and not group.name and key not in fallback_label:
            fallback_label[key] = app_id
        group.pids.append(pid)
        group.memory += mem.rss
        group.swap += vm_swap(pid)
        rss_by_pid[pid] = mem.rss
        best = top_proc.get(key)
        if best is None or mem.rss > best[0]:
            top_proc[key] = (mem.rss, name)

    for key, group in groups.items():
        if not group.name:
            group.name = fallback_label.get(key) or top_proc[key][1]

    def weight(app: App) -> int:
        return app.memory + app.swap

    apps = sorted(groups.values(), key=weight, reverse=True)[:limit]
    if use_pss:
        for app in apps:
            app.memory = sum(_pss(pid, rss_by_pid[pid]) for pid in app.pids)
        apps.sort(key=weight, reverse=True)
    return apps
