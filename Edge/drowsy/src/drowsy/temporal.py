from __future__ import annotations

"""Small temporal filters that do not depend on camera or MediaPipe imports."""

import math
import time


class EmaTracker:
    """Track a boolean state's elapsed-time-weighted exponential average."""

    def __init__(self, time_constant_sec: float = 60.0):
        self.time_constant_sec = max(time_constant_sec, 1e-3)
        self._last_time: float | None = None
        self._ema = 0.0

    def update(self, active: bool, now: float | None = None) -> float:
        now = now if now is not None else time.time()
        value = 1.0 if active else 0.0
        if self._last_time is None:
            # The first sample has no elapsed exposure. Starting at ``value``
            # made one noisy post-calibration frame equivalent to a 100%
            # long-term trend and could jump directly to Level 3.
            self._ema = 0.0
            self._last_time = now
            return self._ema

        elapsed_sec = now - self._last_time
        self._last_time = now
        if elapsed_sec > 0:
            alpha = 1.0 - math.exp(-elapsed_sec / self.time_constant_sec)
            self._ema = alpha * value + (1.0 - alpha) * self._ema
        return self._ema

    def clear(self) -> None:
        self._ema = 0.0
        self._last_time = None
