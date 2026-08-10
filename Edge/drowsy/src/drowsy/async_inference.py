from __future__ import annotations

"""Latest-frame asynchronous inference worker.

The producer never waits for inference. At most one pending frame is retained,
so a slow auxiliary model cannot build an increasingly stale frame backlog.
"""

import queue
import threading
import time
from collections.abc import Callable
from copy import deepcopy
from typing import Any


class LatestFrameInference:
    def __init__(
        self,
        *,
        enabled: bool,
        detector_factory: Callable[[], Any],
        result_mapper: Callable[[Any], Any],
        interval_sec: float,
        stale_after_sec: float,
        on_inference: Callable[[float], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        name: str = "latest-frame-inference",
    ):
        self.enabled = enabled
        self.detector_factory = detector_factory
        self.result_mapper = result_mapper
        self.interval_sec = max(0.0, float(interval_sec))
        self.stale_after_sec = max(0.0, float(stale_after_sec))
        self.on_inference = on_inference
        self.clock = clock
        self.name = name

        self._queue: queue.Queue[Any] = queue.Queue(maxsize=1)
        self._stop_sentinel = object()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._last_submitted_at = float("-inf")
        self._latest_value: Any = None
        self._latest_finished_at: float | None = None
        self._inference_count = 0
        self._replaced_pending_frames = 0
        self._error: str | None = None

    def start(self) -> None:
        if not self.enabled or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=self.name, daemon=True)
        self._thread.start()

    def submit(self, frame: Any) -> bool:
        """Submit a frame without waiting; a pending older frame is replaced."""
        if not self.enabled or self._stop.is_set():
            return False
        now = self.clock()
        with self._lock:
            if now - self._last_submitted_at < self.interval_sec:
                return False
            self._last_submitted_at = now

        frame_copy = frame.copy()
        try:
            self._queue.put_nowait(frame_copy)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            self._queue.put_nowait(frame_copy)
            with self._lock:
                self._replaced_pending_frames += 1
        return True

    def latest(self, now: float | None = None) -> Any:
        """Return the latest non-stale value without blocking."""
        if not self.enabled:
            return None
        now = self.clock() if now is None else now
        with self._lock:
            finished_at = self._latest_finished_at
            value = self._latest_value
        if finished_at is None or now - finished_at > self.stale_after_sec:
            return None
        if hasattr(value, "copy"):
            return value.copy()
        return deepcopy(value)

    def status(self, now: float | None = None) -> dict[str, Any]:
        now = self.clock() if now is None else now
        with self._lock:
            finished_at = self._latest_finished_at
            return {
                "enabled": self.enabled,
                "mode": "async_latest_frame" if self.enabled else "disabled",
                "interval_ms": round(self.interval_sec * 1000, 3),
                "stale_after_ms": round(self.stale_after_sec * 1000, 3),
                "latest_result_age_ms": (
                    round(max(0.0, now - finished_at) * 1000, 3)
                    if finished_at is not None
                    else None
                ),
                "inference_count": self._inference_count,
                "replaced_pending_frames": self._replaced_pending_frames,
                "error": self._error,
            }

    def stop(self) -> None:
        if not self.enabled:
            return
        self._stop.set()
        try:
            self._queue.put_nowait(self._stop_sentinel)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            self._queue.put_nowait(self._stop_sentinel)
        if self._thread:
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        detector = None
        try:
            detector = self.detector_factory()
            while not self._stop.is_set():
                frame = self._queue.get()
                if frame is self._stop_sentinel:
                    break
                started_at = self.clock()
                result = detector.process(frame)
                finished_at = self.clock()
                value = self.result_mapper(result)
                if hasattr(value, "copy"):
                    value = value.copy()
                else:
                    value = deepcopy(value)
                with self._lock:
                    self._latest_value = value
                    self._latest_finished_at = finished_at
                    self._inference_count += 1
                if self.on_inference:
                    self.on_inference((finished_at - started_at) * 1000.0)
        except Exception as exc:
            with self._lock:
                self._latest_value = None
                self._latest_finished_at = None
                self._error = f"{type(exc).__name__}: {exc}"
        finally:
            if detector is not None:
                close = getattr(detector, "close", None)
                if callable(close):
                    close()
