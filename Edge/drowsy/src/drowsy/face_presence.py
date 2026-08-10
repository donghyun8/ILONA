from __future__ import annotations

from dataclasses import dataclass


@dataclass
class FacePresenceLatch:
    """Asymmetric hysteresis for detector dropouts and reacquisition.

    Presence survives a short raw miss, while a previously lost face must be
    seen continuously for ``reacquire_sec`` before becoming present again.
    This prevents one lucky frame inside a long miss from creating a brief
    detected island followed by another three-second missing transition.
    """

    grace_sec: float = 0.75
    reacquire_sec: float = 0.35
    last_seen_at: float | None = None
    reacquire_started_at: float | None = None
    present: bool = False

    def update(self, raw_found: bool, now: float) -> bool:
        if raw_found:
            if self.present:
                self.last_seen_at = now
                self.reacquire_started_at = None
                return True
            if self.reacquire_started_at is None:
                self.reacquire_started_at = now
            if now - self.reacquire_started_at < self.reacquire_sec:
                return False
            self.present = True
            self.last_seen_at = now
            self.reacquire_started_at = None
            return True
        self.reacquire_started_at = None
        if (
            self.present
            and self.last_seen_at is not None
            and now - self.last_seen_at <= self.grace_sec
        ):
            return True
        self.present = False
        return False

    def reset(self) -> None:
        self.last_seen_at = None
        self.reacquire_started_at = None
        self.present = False
