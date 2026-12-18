"""Memory over time: a short RAM history and how fast each application grows."""

from __future__ import annotations

from collections import deque
from typing import Deque, Dict, Iterable, Optional, Tuple

from ram_guard.memory import format_bytes

MB = 1024 ** 2
HISTORY_SECONDS = 600.0
GROWTH_WINDOW = 300.0
GROWTH_MIN_SPAN = 30.0  # fewer seconds of samples than this give no rate
GROWTH_ALERT = 100 * MB  # bytes per minute worth pointing out
STEADY = 50 * MB


class History:
    """(time, RAM percent, RAM used) for the last `seconds`."""

    def __init__(self, seconds: float = HISTORY_SECONDS) -> None:
        self.seconds = seconds
        self.points: Deque[Tuple[float, float, int]] = deque()

    def add(self, now: float, percent: float, used: int) -> None:
        self.points.append((now, percent, used))
        while self.points and now - self.points[0][0] > self.seconds:
            self.points.popleft()

    def span(self) -> float:
        return self.points[-1][0] - self.points[0][0] if len(self.points) > 1 else 0.0

    def change(self) -> Optional[int]:
        """RAM used now minus at the start of the history; None with fewer than two points."""
        if len(self.points) < 2:
            return None
        return self.points[-1][2] - self.points[0][2]

    def describe(self) -> str:
        change = self.change()
        if change is None:
            return ""
        minutes = max(1, round(self.span() / 60))
        if abs(change) < STEADY:
            return f"steady for {minutes} min"
        sign = "+" if change > 0 else "−"
        return f"{sign}{format_bytes(abs(change))} in {minutes} min"


class Growth:
    """Per-application memory samples, to spot apps that keep growing."""

    def __init__(self, window: float = GROWTH_WINDOW, min_span: float = GROWTH_MIN_SPAN) -> None:
        self.window = window
        self.min_span = min_span
        self.samples: Dict[str, Deque[Tuple[float, int]]] = {}

    def update(self, sizes: Iterable[Tuple[str, int]], now: float) -> None:
        seen = set()
        for key, size in sizes:
            samples = self.samples.setdefault(key, deque())
            samples.append((now, size))
            while now - samples[0][0] > self.window:
                samples.popleft()
            seen.add(key)
        for key in list(self.samples):
            if key not in seen:
                del self.samples[key]

    def rate(self, key: str) -> Optional[float]:
        """Bytes per minute over the window, or None without enough samples."""
        samples = self.samples.get(key)
        if not samples or len(samples) < 2:
            return None
        span = samples[-1][0] - samples[0][0]
        if span < self.min_span:
            return None
        return (samples[-1][1] - samples[0][1]) * 60 / span

    def growing(self, key: str) -> Optional[float]:
        rate = self.rate(key)
        return rate if rate is not None and rate >= GROWTH_ALERT else None


def describe_rate(rate: float) -> str:
    return f"+{format_bytes(int(rate))}/min"
