"""Installing and removing the desktop entries; starting and stopping the monitor."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from typing import Dict, List, Optional

import psutil

from ram_guard import APP_ID
from ram_guard.state import config_dir, log, pid_path, state_dir

LEGACY_AUTOSTART = "ram-guard.desktop"
SESSION_VARS = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")


def _config_home() -> str:
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def _data_home() -> str:
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


def autostart_path() -> str:
    return os.path.join(_config_home(), "autostart", APP_ID + ".desktop")


def application_path() -> str:
    return os.path.join(_data_home(), "applications", APP_ID + ".desktop")


def command() -> List[str]:
    """How to start this installation of RAM Guard."""
    return [sys.executable, "-m", "ram_guard"]


def _exec_line(extra: str = "") -> str:
    parts = command()
    line = " ".join(f'"{p}"' if " " in p else p for p in parts)
    return f"{line} {extra}".rstrip()


def desktop_entry(autostart: bool) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Name=RAM Guard",
        "Name[ru]=RAM Guard",
        "Comment=Warns when memory runs low and lets you choose apps to close",
        "Comment[ru]=Предупреждает о нехватке памяти и даёт выбрать, какие программы закрыть",
        "Icon=dialog-warning",
        f"Exec={_exec_line('--background' if autostart else '')}",
        "Terminal=false",
        "Categories=System;Monitor;",
        "Keywords=memory;ram;swap;oom;",
        "StartupNotify=false",
    ]
    if autostart:
        lines += ["NoDisplay=true", "X-GNOME-Autostart-enabled=true"]
    return "\n".join(lines) + "\n"


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o644)


def ensure_application_entry() -> None:
    """GNOME shows an app's notifications only if a matching .desktop file exists."""
    path = application_path()
    text = desktop_entry(autostart=False)
    try:
        with open(path, encoding="utf-8") as handle:
            if handle.read() == text:
                return
    except OSError:
        pass
    _write(path, text)


def _legacy_autostart() -> str:
    return os.path.join(_config_home(), "autostart", LEGACY_AUTOSTART)


def install() -> List[str]:
    """Write autostart and menu entries. Returns the written paths."""
    _write(autostart_path(), desktop_entry(autostart=True))
    _write(application_path(), desktop_entry(autostart=False))
    written = [autostart_path(), application_path()]
    legacy = _legacy_autostart()
    if os.path.exists(legacy):
        os.remove(legacy)
        log(f"removed legacy autostart {legacy}")
    log("autostart installed")
    return written


def _running_pids(legacy_only: bool = False) -> List[int]:
    """PIDs of this user's running monitors: from the pid file, plus the legacy script."""
    found = set()
    if not legacy_only:
        try:
            with open(pid_path(), encoding="ascii") as handle:
                found.add(int(handle.read().strip()))
        except (OSError, ValueError):
            pass
    uid = os.getuid()
    for proc in psutil.process_iter(["pid", "cmdline", "uids"]):
        uids = proc.info.get("uids")
        cmdline = proc.info.get("cmdline") or []
        if uids is not None and uids.real == uid and any(
            part.endswith("ram_guard.py") for part in cmdline
        ):
            found.add(proc.info["pid"])
    me = os.getpid()
    return sorted(pid for pid in found if pid != me and psutil.pid_exists(pid))


def stop(legacy_only: bool = False) -> List[int]:
    pids = _running_pids(legacy_only)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
    if pids:
        psutil.wait_procs([p for p in map(_proc_or_none, pids) if p], timeout=3)
    return pids


def _proc_or_none(pid: int) -> Optional[psutil.Process]:
    try:
        return psutil.Process(pid)
    except psutil.NoSuchProcess:
        return None


def uninstall(purge: bool = False) -> List[str]:
    """Stop the monitor and remove entries. With purge, also settings and log."""
    stop()
    removed = []
    for path in (autostart_path(), application_path(), _legacy_autostart()):
        if os.path.exists(path):
            os.remove(path)
            removed.append(path)
    if purge:
        for directory in (config_dir(), state_dir()):
            if os.path.isdir(directory):
                shutil.rmtree(directory)
                removed.append(directory)
    return removed


def session_env() -> Dict[str, str]:
    """Environment with display variables; borrowed from gnome-session if missing."""
    env = dict(os.environ)
    if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        return env
    uid = os.getuid()
    for proc in psutil.process_iter(["name", "uids", "pid"]):
        uids = proc.info.get("uids")
        name = proc.info.get("name") or ""
        if uids is None or uids.real != uid or not name.startswith("gnome-session"):
            continue
        try:
            with open(f"/proc/{proc.info['pid']}/environ", "rb") as handle:
                items = handle.read().split(b"\0")
        except OSError:
            continue
        for item in items:
            key, _sep, value = item.decode("utf-8", "replace").partition("=")
            if key in SESSION_VARS:
                env[key] = value
        break
    return env


def start_background() -> Optional[int]:
    """Start the monitor detached from the terminal. None if there is no graphical session."""
    env = session_env()
    if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        return None
    os.makedirs(state_dir(), exist_ok=True)
    out = open(os.path.join(state_dir(), "stdout.log"), "ab")
    proc = subprocess.Popen(
        command() + ["--background"],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=out,
        stderr=out,
        start_new_session=True,
    )
    out.close()
    return proc.pid
