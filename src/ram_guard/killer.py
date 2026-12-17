"""Closing processes: SIGTERM first, SIGKILL for the ones that stay."""

from __future__ import annotations

from typing import List, Tuple

import psutil

TERM_TIMEOUT = 5
KILL_TIMEOUT = 2


def close_pids(pids: List[int]) -> Tuple[List[int], List[int]]:
    """Return (closed, failed) PIDs. Blocks up to TERM_TIMEOUT + KILL_TIMEOUT seconds."""
    procs = []
    failed: List[int] = []
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            proc.terminate()
            procs.append(proc)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            failed.append(pid)
    _gone, alive = psutil.wait_procs(procs, timeout=TERM_TIMEOUT)
    still_alive = []
    for proc in alive:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            failed.append(proc.pid)
            continue
        still_alive.append(proc)
    if still_alive:
        _gone_after, remaining = psutil.wait_procs(still_alive, timeout=KILL_TIMEOUT)
        failed.extend(proc.pid for proc in remaining)
    closed = [proc.pid for proc in procs if not proc.is_running()]
    return closed, failed
