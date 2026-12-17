"""Pausing warnings for a while or for good; kept in the state dir so it survives restarts."""

from __future__ import annotations

import math
import os
import re
import time
from typing import Optional

from ram_guard.state import log, state_dir

FOREVER = math.inf
# Parameter of the "pause" action that means "don't warn again".
FOREVER_SECONDS = -1
UNITS = {"m": 60, "h": 3600, "d": 86400}


def pause_path() -> str:
    return os.path.join(state_dir(), "paused-until")


def load(now: Optional[float] = None) -> float:
    """Epoch until which warnings are paused, FOREVER, or 0 when not paused."""
    now = time.time() if now is None else now
    try:
        with open(pause_path(), encoding="ascii") as handle:
            text = handle.read().strip()
    except OSError:
        return 0.0
    if text == "forever":
        return FOREVER
    try:
        until = float(text)
    except ValueError:
        return 0.0
    return until if until > now else 0.0


def save(until: float) -> None:
    path = pause_path()
    if not until:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as handle:
        handle.write("forever" if until == FOREVER else f"{until:.0f}")
    os.replace(tmp, path)


def until_for(seconds: int, now: Optional[float] = None) -> float:
    now = time.time() if now is None else now
    return FOREVER if seconds < 0 else now + seconds


def pause_for(seconds: int) -> float:
    until = until_for(seconds)
    try:
        save(until)
    except OSError as exc:
        log(f"cannot save pause: {exc}")
    log("warnings off until resumed" if until == FOREVER else f"warnings paused for {seconds} s")
    return until


def resume() -> None:
    try:
        save(0)
    except OSError as exc:
        log(f"cannot clear pause: {exc}")
    log("warnings resumed")


def parse_duration(text: str) -> int:
    """'90m', '1h', '2d', 'forever' -> seconds (FOREVER_SECONDS for forever)."""
    text = text.strip().lower()
    if text in ("forever", "off", "never"):
        return FOREVER_SECONDS
    match = re.fullmatch(r"(\d+)\s*([mhd]?)", text)
    if not match or int(match.group(1)) == 0:
        raise ValueError(text)
    return int(match.group(1)) * UNITS[match.group(2) or "m"]


def describe(until: float, now: Optional[float] = None) -> Optional[str]:
    """Human-readable pause state, None when warnings are on."""
    now = time.time() if now is None else now
    if not until or until <= now:
        return None
    if until == FOREVER:
        return "Warnings are off (“Don't warn again”)."
    moment = time.localtime(until)
    same_day = time.localtime(now)[:3] == moment[:3]
    return "Warnings paused until " + time.strftime("%H:%M" if same_day else "%b %d %H:%M", moment) + "."
