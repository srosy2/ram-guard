"""XDG paths and the activity log."""

from __future__ import annotations

import os
from datetime import datetime


def _xdg(var: str, default: str) -> str:
    return os.environ.get(var) or os.path.expanduser(default)


def config_dir() -> str:
    return os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), "ram-guard")


def state_dir() -> str:
    return os.path.join(_xdg("XDG_STATE_HOME", "~/.local/state"), "ram-guard")


def runtime_dir() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def log_path() -> str:
    return os.path.join(state_dir(), "ram-guard.log")


def pid_path() -> str:
    return os.path.join(runtime_dir(), "ram-guard.pid")


def log(message: str) -> None:
    try:
        os.makedirs(state_dir(), exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path(), "a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")
    except OSError:
        pass
