"""Moving swapped-out memory back to RAM (swapoff + swapon) and advice about swap."""

from __future__ import annotations

import shlex
import shutil
import subprocess
from dataclasses import dataclass
from typing import List, Optional, Tuple

import psutil

from ram_guard.memory import format_bytes

SWAPS_PATH = "/proc/swaps"
# RAM that must stay free after swap is moved back, so swapoff itself cannot run out of memory.
MARGIN = 512 * 1024 ** 2
SMALL_SWAP = 4 * 1024 ** 3


@dataclass
class SwapDevice:
    path: str
    priority: int


@dataclass
class FreePlan:
    swap_used: int
    available: int

    @property
    def needed(self) -> int:
        return self.swap_used + MARGIN

    @property
    def possible(self) -> bool:
        return self.swap_used > 0 and self.available >= self.needed

    @property
    def shortfall(self) -> int:
        return max(0, self.needed - self.available)


def plan(swap_used: Optional[int] = None, available: Optional[int] = None) -> FreePlan:
    if swap_used is None:
        swap_used = psutil.swap_memory().used
    if available is None:
        available = psutil.virtual_memory().available
    return FreePlan(swap_used=swap_used, available=available)


def devices(path: str = SWAPS_PATH) -> List[SwapDevice]:
    """Active swap devices and files from /proc/swaps."""
    found = []
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()[1:]
    except OSError:
        return found
    for line in lines:
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            priority = int(parts[4])
        except ValueError:
            priority = -1
        found.append(SwapDevice(path=parts[0].replace("\\040", " "), priority=priority))
    return found


def free_script(swap_devices: List[SwapDevice], prefix: str = "") -> str:
    """Shell commands that turn each device off and on again with its old priority.

    Negative priorities are assigned by the kernel and cannot be passed to swapon -p.
    """
    steps = []
    for device in swap_devices:
        path = shlex.quote(device.path)
        swapon = f"swapon -p {device.priority} {path}" if device.priority >= 0 else f"swapon {path}"
        steps.append(f"{prefix}swapoff {path} && {prefix}{swapon}")
    return " && ".join(steps)


def pkexec() -> Optional[str]:
    return shutil.which("pkexec")


def free_swap() -> Tuple[bool, str]:
    """Ask for the admin password via polkit and move swap back to RAM. Blocks until done."""
    tool = pkexec()
    if tool is None:
        return False, f"pkexec is not installed; run: {manual_command()}"
    swap_devices = devices()
    if not swap_devices:
        return False, "No active swap."
    result = subprocess.run(
        [tool, "/bin/sh", "-c", free_script(swap_devices)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    if result.returncode == 0:
        return True, "Swap moved back to RAM."
    if result.returncode in (126, 127):
        return False, "Not authorized; swap was not changed."
    error = (result.stderr or result.stdout).strip().splitlines()
    return False, "Could not free swap: " + (error[-1] if error else f"exit code {result.returncode}")


def manual_command() -> str:
    return free_script(devices(), prefix="sudo ") or "sudo swapoff -a && sudo swapon -a"


def advice(swap_total: int, swap_percent: float) -> Optional[str]:
    """A hint when swap is constantly full because it is small."""
    if swap_total and swap_total < SMALL_SWAP and swap_percent >= 90:
        return (
            f"Swap is only {format_bytes(swap_total)} and keeps filling up; "
            "zram or a larger swap file helps (see README, “Swap”)."
        )
    return None
