"""Settings stored in ~/.config/ram-guard/config.ini."""

from __future__ import annotations

import configparser
import os
from dataclasses import asdict, dataclass, fields
from typing import Dict, Optional, Tuple

from ram_guard.state import config_dir, log

SECTION = "general"

# Allowed (min, max) for numeric settings; shared by the config file, CLI and UI.
RANGES: Dict[str, Tuple[float, float]] = {
    "ram_threshold": (50, 99),
    "swap_threshold": (10, 100),
    "psi_threshold": (1, 100),
    "interval": (1, 3600),
    "snooze": (0, 86400),
}

THEMES = ("pressure", "gauge", "calm")


@dataclass
class Settings:
    ram_threshold: float = 90.0
    swap_enabled: bool = True
    swap_threshold: float = 90.0
    psi_enabled: bool = True
    psi_threshold: float = 15.0
    interval: int = 5
    snooze: int = 300
    theme: str = THEMES[0]


def config_path() -> str:
    return os.path.join(config_dir(), "config.ini")


def in_range(key: str, value: float) -> bool:
    low, high = RANGES[key]
    return low <= value <= high


def load(path: Optional[str] = None) -> Settings:
    """Read settings; invalid or missing values fall back to defaults."""
    path = path or config_path()
    settings = Settings()
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except configparser.Error as exc:
        log(f"config: cannot parse {path}: {exc}")
        return settings
    if not parser.has_section(SECTION):
        return settings
    section = parser[SECTION]
    for field in fields(Settings):
        if field.name not in section:
            continue
        raw = section[field.name].strip()
        default = getattr(settings, field.name)
        if isinstance(default, str):
            if field.name == "theme" and raw not in THEMES:
                log(f"config: unknown theme {raw!r}, using {default}")
            else:
                setattr(settings, field.name, raw)
            continue
        try:
            if isinstance(default, bool):
                value = section.getboolean(field.name)
            elif isinstance(default, int):
                value = int(raw)
            else:
                value = float(raw)
        except ValueError:
            log(f"config: bad value {field.name}={raw!r}, using {default}")
            continue
        if field.name in RANGES and not in_range(field.name, value):
            log(f"config: {field.name}={raw} out of range {RANGES[field.name]}, using {default}")
            continue
        setattr(settings, field.name, value)
    return settings


def save(settings: Settings, path: Optional[str] = None) -> str:
    path = path or config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    parser = configparser.ConfigParser(interpolation=None)
    parser[SECTION] = {}
    for key, value in asdict(settings).items():
        if isinstance(value, bool):
            parser[SECTION][key] = "true" if value else "false"
        elif isinstance(value, float) and value.is_integer():
            parser[SECTION][key] = str(int(value))
        else:
            parser[SECTION][key] = str(value)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        parser.write(handle)
    os.replace(tmp, path)
    return path
