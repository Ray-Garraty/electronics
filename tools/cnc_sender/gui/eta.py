"""Shared ETA estimate for progress-driven runs."""

from __future__ import annotations

import math
import time
from collections.abc import Callable

ETA_PLACEHOLDER = "ETA: —"
_MIN_ELAPSED_S = 10.0
_MAX_REASONABLE_S = 3600.0
_SAMPLE_LIMIT = 8
_MAX_GAP_S = 2.0


class EtaTracker:
    """Estimate remaining time from progress samples; paused time is excluded."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        formatter: Callable[[float], str] | None = None,
        max_gap_s: float | None = _MAX_GAP_S,
    ) -> None:
        self._clock = clock
        self._formatter = format_duration if formatter is None else formatter
        self._max_gap_s = max_gap_s
        self._started = False
        self._running = False
        self._run_started_at = 0.0
        self._active_before = 0.0
        self._samples: list[tuple[float, int]] = []
        self._done = 0
        self._last_tick: float | None = None

    def begin(self) -> None:
        self._started = True
        self._running = True
        self._active_before = 0.0
        self._run_started_at = self._clock()
        self._samples = [(0.0, 0)]
        self._done = 0
        self._last_tick = None

    def pause(self) -> None:
        if not self._started or not self._running:
            return
        self._active_before = self._active_time()
        self._running = False

    def resume(self) -> None:
        if not self._started or self._running:
            return
        self._run_started_at = self._clock()
        self._running = True

    def reset(self) -> None:
        self._started = False
        self._running = False
        self._active_before = 0.0
        self._run_started_at = 0.0
        self._samples = []
        self._done = 0
        self._last_tick = None

    def _active_time(self) -> float:
        if not self._started:
            return 0.0
        if not self._running:
            return self._active_before
        return self._active_before + (self._clock() - self._run_started_at)

    def update(self, done: int, total: int) -> str:
        if total <= 0 or done < 0:
            self.reset()
            return ETA_PLACEHOLDER
        if not self._started:
            self.begin()
        now = self._active_time()
        if (
            self._running
            and self._max_gap_s is not None
            and self._last_tick is not None
            and now - self._last_tick > self._max_gap_s
        ):
            self._run_started_at += now - self._last_tick - self._max_gap_s
            now = self._active_time()
        self._last_tick = now
        if done > self._done:
            self._done = done
            self._samples.append((now, done))
            if len(self._samples) > _SAMPLE_LIMIT:
                self._samples = [self._samples[0], *self._samples[-(_SAMPLE_LIMIT - 1) :]]
        return self._estimate(now, done, total)

    def _estimate(self, now: float, done: int, total: int) -> str:
        if done <= 0 or now < _MIN_ELAPSED_S:
            return ETA_PLACEHOLDER
        if done >= total:
            return f"ETA: {self._formatter(0.0)}"
        if len(self._samples) < 2:
            return ETA_PLACEHOLDER
        anchor_time, anchor_done = self._samples[0]
        span_done = done - anchor_done
        span_time = now - anchor_time
        if span_done <= 0 or span_time <= 0:
            return ETA_PLACEHOLDER
        eta_seconds = (total - done) * span_time / span_done
        if not math.isfinite(eta_seconds) or eta_seconds > _MAX_REASONABLE_S:
            return ETA_PLACEHOLDER
        return f"ETA: {self._formatter(eta_seconds)}"


def format_duration(seconds: float) -> str:
    total = max(0, round(seconds))
    if total < 60:
        return f"{total} с"
    minutes, remainder = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} мин {remainder:02d} с"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} ч {minutes:02d} мин"


def format_mmss(seconds: float) -> str:
    total = max(0, round(seconds))
    minutes, remainder = divmod(total, 60)
    return f"{minutes:02d}:{remainder:02d}"
