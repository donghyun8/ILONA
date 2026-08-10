from __future__ import annotations

"""Thread-safe publication of complete WAV replies to connected phone clients."""

import threading
import time
from collections.abc import Callable
from copy import deepcopy
from typing import Any


class PhoneAudioHub:
    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers: set[Callable[[dict[str, Any], bytes], None]] = set()
        self._sequence = 0
        self._latest: tuple[dict[str, Any], bytes] | None = None
        self._latest_reply_id_by_kind: dict[str, int] = {}

    def publish(
        self,
        wav_bytes: bytes,
        *,
        event_id: int,
        server_roundtrip_ms: float | None = None,
        trace_id: str | None = None,
        kind: str = "voice_reply",
        priority: int = 10,
        interrupt: bool = False,
        queue_policy: str = "fifo",
        conversation_session_id: str | None = None,
        conversation_turn_index: int | None = None,
        delivery_attempt: int = 1,
    ) -> dict[str, Any]:
        if queue_policy not in {"fifo", "replace_same_kind"}:
            raise ValueError(f"unsupported audio queue policy: {queue_policy}")
        with self._lock:
            self._sequence += 1
            subscribers = tuple(self._subscribers)
            supersedes_reply_id = (
                self._latest_reply_id_by_kind.get(kind)
                if queue_policy == "replace_same_kind"
                else None
            )
            metadata = {
                "type": "voice_audio",
                "reply_id": self._sequence,
                "event_id": event_id,
                "kind": kind,
                "priority": int(priority),
                "interrupt": bool(interrupt),
                "queue_policy": queue_policy,
                "supersedes_reply_id": supersedes_reply_id,
                "bytes": len(wav_bytes),
                "server_roundtrip_ms": server_roundtrip_ms,
                "trace_id": trace_id,
                "conversation_session_id": conversation_session_id,
                "conversation_turn_index": conversation_turn_index,
                "delivery_attempt": int(delivery_attempt),
                "timestamp": time.time(),
                "delivered_clients": len(subscribers),
            }
            self._latest_reply_id_by_kind[kind] = self._sequence
            self._latest = (deepcopy(metadata), bytes(wav_bytes))
        for subscriber in subscribers:
            subscriber(deepcopy(metadata), wav_bytes)
        return metadata

    def latest(self) -> tuple[dict[str, Any], bytes] | None:
        with self._lock:
            if self._latest is None:
                return None
            metadata, wav_bytes = self._latest
            return deepcopy(metadata), bytes(wav_bytes)

    def subscribe(
        self,
        subscriber: Callable[[dict[str, Any], bytes], None],
    ) -> Callable[[], None]:
        with self._lock:
            self._subscribers.add(subscriber)

        def unsubscribe() -> None:
            with self._lock:
                self._subscribers.discard(subscriber)

        return unsubscribe

    def status(self) -> dict[str, Any]:
        with self._lock:
            latest = deepcopy(self._latest[0]) if self._latest else None
            return {
                "connected_clients": len(self._subscribers),
                "latest": latest,
                "latest_reply_id_by_kind": deepcopy(
                    self._latest_reply_id_by_kind
                ),
            }

    @staticmethod
    def replaces_pending(
        existing: dict[str, Any],
        incoming: dict[str, Any],
    ) -> bool:
        return (
            incoming.get("queue_policy") == "replace_same_kind"
            and incoming.get("kind") == existing.get("kind")
        )
