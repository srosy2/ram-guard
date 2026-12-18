"""Memory readings and the decision whether to warn."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import psutil

from ram_guard.config import Settings

PSI_PATH = "/proc/pressure/memory"
# Full swap alone is harmless (old pages parked on disk). It is worth a warning only
# when RAM is also getting tight or the system is already waiting for memory.
SWAP_RAM_GATE = 80.0
SWAP_PSI_GATE = 1.0
# Once warning, a reading must drop this far below a limit to count as normal again,
# so values hovering around the limit do not switch the warning on and off.
HYSTERESIS = 5.0
PSI_HYSTERESIS = 0.5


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
        return "{value:.1f} GB".format(value=num / 1024 ** 3)
    return "{value:.0f} MB".format(value=num / 1024 ** 2)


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


def swap_is_risky(snap: Snapshot, settings: Settings, alerting: bool = False) -> bool:
    ram_gate = min(SWAP_RAM_GATE, settings.ram_threshold) - (HYSTERESIS if alerting else 0)
    psi_gate = SWAP_PSI_GATE * (PSI_HYSTERESIS if alerting else 1)
    stalled = snap.psi_some_avg10 is not None and snap.psi_some_avg10 >= psi_gate
    return snap.ram_percent >= ram_gate or stalled


def alert_reasons(snap: Snapshot, settings: Settings, alerting: bool = False) -> List[str]:
    """Human-readable reasons to warn; empty list means everything is fine.

    alerting: a warning is already active, so limits are lowered by the hysteresis.
    """
    margin = HYSTERESIS if alerting else 0.0
    psi_factor = PSI_HYSTERESIS if alerting else 1.0
    reasons = []
    if snap.ram_percent > settings.ram_threshold - margin:
        reasons.append("RAM is {percent:.0f}% full".format(percent=snap.ram_percent))
    if (
        settings.swap_enabled
        and snap.swap_total > 0
        and snap.swap_percent > settings.swap_threshold - margin
        and swap_is_risky(snap, settings, alerting)
    ):
        reasons.append("Swap is {percent:.0f}% full".format(percent=snap.swap_percent))
    if (
        settings.psi_enabled
        and snap.psi_some_avg10 is not None
        and snap.psi_some_avg10 > settings.psi_threshold * psi_factor
    ):
        reasons.append(
            "System is stalled on memory {percent:.0f}% of the time".format(
                percent=snap.psi_some_avg10
            )
        )
    return reasons


def summary(snap: Snapshot) -> str:
    text = "RAM {percent:.0f}% ({used} of {total})".format(
        percent=snap.ram_percent,
        used=format_bytes(snap.ram_used),
        total=format_bytes(snap.ram_total),
    )
    if snap.swap_total:
        text += ", " + "swap {percent:.0f}% ({used} of {total})".format(
            percent=snap.swap_percent,
            used=format_bytes(snap.swap_used),
            total=format_bytes(snap.swap_total),
        )
    return text
