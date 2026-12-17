"""Memory readings and the decision whether to warn."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import psutil

from ram_guard.config import Settings
from ram_guard.i18n import _

PSI_PATH = "/proc/pressure/memory"


@dataclass
class Snapshot:
    ram_percent: float
    ram_used: int
    ram_total: int
    swap_percent: float
    swap_used: int
    swap_total: int
    psi_some_avg10: Optional[float]


def format_bytes(num: int) -> str:
    if num >= 1024 ** 3:
        return _("{value:.1f} GB").format(value=num / 1024 ** 3)
    return _("{value:.0f} MB").format(value=num / 1024 ** 2)


def read_psi(path: str = PSI_PATH) -> Optional[float]:
    """`some avg10` from PSI, or None when the kernel does not provide it."""
    try:
        with open(path, encoding="ascii") as handle:
            for line in handle:
                parts = line.split()
                if parts and parts[0] == "some":
                    for part in parts[1:]:
                        key, _sep, value = part.partition("=")
                        if key == "avg10":
                            return float(value)
    except (OSError, ValueError):
        return None
    return None


def snapshot(psi_path: str = PSI_PATH) -> Snapshot:
    mem = psutil.virtual_memory()
    swap = psutil.swap_memory()
    return Snapshot(
        ram_percent=mem.percent,
        ram_used=mem.total - mem.available,
        ram_total=mem.total,
        swap_percent=swap.percent if swap.total else 0.0,
        swap_used=swap.used,
        swap_total=swap.total,
        psi_some_avg10=read_psi(psi_path),
    )


def alert_reasons(snap: Snapshot, settings: Settings) -> List[str]:
    """Human-readable reasons to warn; empty list means everything is fine."""
    reasons = []
    if snap.ram_percent > settings.ram_threshold:
        reasons.append(_("RAM is {percent:.0f}% full").format(percent=snap.ram_percent))
    if (
        settings.swap_enabled
        and snap.swap_total > 0
        and snap.swap_percent > settings.swap_threshold
    ):
        reasons.append(_("Swap is {percent:.0f}% full").format(percent=snap.swap_percent))
    if (
        settings.psi_enabled
        and snap.psi_some_avg10 is not None
        and snap.psi_some_avg10 > settings.psi_threshold
    ):
        reasons.append(
            _("System is stalled on memory {percent:.0f}% of the time").format(
                percent=snap.psi_some_avg10
            )
        )
    return reasons


def summary(snap: Snapshot) -> str:
    text = _("RAM {percent:.0f}% ({used} of {total})").format(
        percent=snap.ram_percent,
        used=format_bytes(snap.ram_used),
        total=format_bytes(snap.ram_total),
    )
    if snap.swap_total:
        text += ", " + _("swap {percent:.0f}% ({used} of {total})").format(
            percent=snap.swap_percent,
            used=format_bytes(snap.swap_used),
            total=format_bytes(snap.swap_total),
        )
    return text
