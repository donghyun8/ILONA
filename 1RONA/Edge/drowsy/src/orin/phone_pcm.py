from __future__ import annotations

"""Thread-safe raw PCM reply relay for low-latency phone playback."""

import threading
import time
from collections.abc import Callable
from copy import deepcopy
from typing import Any


StreamSubscriber = Callable[[str, dict[str, Any], bytes | None], None]


class PhonePcmStreamHub:
    """Validate one active PCM reply and publish ordered events to phones."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers: set[StreamSubscriber] = set()
        self._active: dict[str, Any] | None = None
        self._latest: dict[str, Any] | None = None

    def start(self, metadata: dict[str, Any]) -> dict[str, Any]:
        stream_id = str(metadata.get("stream_id", "")).strip()
        utterance_id = str(metadata.get("utterance_id", "")).strip()
        if not stream_id or not utterance_id:
            raise ValueError("stream_id and utterance_id are required")
        sample_rate = int(metadata.get("sample_rate", 0))
        channels = int(metadata.get("channels", 0))
        sample_format = str(metadata.get("sample_format", ""))
        if sample_rate <= 0 or channels != 1 or sample_format != "s16le":
            raise ValueError(
                "PCM stream must be positive-rate mono signed PCM16LE"
            )
        previous = None
        with self._lock:
            if self._active is not None:
                previous = deepcopy(self._active)
            active = {
                **deepcopy(metadata),
                "type": "pcm_stream_start",
                "stream_id": stream_id,
                "utterance_id": utterance_id,
                "sample_rate": sample_rate,
                "channels": channels,
                "sample_format": sample_format,
                "next_sequence": 0,
                "received_chunks": 0,
                "received_bytes": 0,
                "started_monotonic_ns": time.monotonic_ns(),
                "timestamp": time.time(),
                "delivered_clients": len(self._subscribers),
            }
            self._active = active
            subscribers = tuple(self._subscribers)
        if previous is not None:
            self._publish_to(
                subscribers,
                "cancel",
                {
                    **previous,
                    "type": "pcm_stream_cancel",
                    "reason": "superseded_by_new_stream",
                },
                None,
            )
        self._publish_to(subscribers, "start", active, None)
        return deepcopy(active)

    def chunk(
        self,
        pcm: bytes,
        *,
        stream_id: str,
        utterance_id: str,
        generation_id: int,
        audio_version: int,
        sequence: int,
    ) -> dict[str, Any]:
        if not pcm or len(pcm) % 2:
            raise ValueError("PCM chunk must contain aligned int16 samples")
        with self._lock:
            active = self._require_active(
                stream_id,
                utterance_id,
                generation_id,
                audio_version,
            )
            expected_sequence = int(active["next_sequence"])
            if int(sequence) != expected_sequence:
                raise ValueError(
                    "PCM chunk sequence mismatch: "
                    f"expected={expected_sequence}, received={sequence}"
                )
            active["next_sequence"] = expected_sequence + 1
            active["received_chunks"] = int(active["received_chunks"]) + 1
            active["received_bytes"] = int(active["received_bytes"]) + len(pcm)
            if active["received_chunks"] == 1:
                active["first_chunk_monotonic_ns"] = time.monotonic_ns()
            metadata = {
                "type": "pcm_stream_chunk",
                "stream_id": stream_id,
                "utterance_id": utterance_id,
                "generation_id": int(generation_id),
                "audio_version": int(audio_version),
                "sequence": int(sequence),
                "bytes": len(pcm),
                "received_bytes": active["received_bytes"],
                "received_chunks": active["received_chunks"],
            }
            subscribers = tuple(self._subscribers)
        self._publish_to(subscribers, "chunk", metadata, bytes(pcm))
        return metadata

    def end(self, metadata: dict[str, Any]) -> dict[str, Any]:
        stream_id = str(metadata.get("stream_id", ""))
        utterance_id = str(metadata.get("utterance_id", ""))
        generation_id = int(metadata.get("generation_id", 0))
        audio_version = int(metadata.get("audio_version", 0))
        with self._lock:
            active = self._require_active(
                stream_id,
                utterance_id,
                generation_id,
                audio_version,
            )
            received_bytes = int(active["received_bytes"])
            received_chunks = int(active["received_chunks"])
            declared_bytes = metadata.get(
                "total_bytes", metadata.get("received_bytes")
            )
            declared_chunks = metadata.get(
                "total_chunks", metadata.get("received_chunks")
            )
            if declared_bytes is not None and int(declared_bytes) != received_bytes:
                raise ValueError(
                    "PCM total byte mismatch: "
                    f"declared={declared_bytes}, received={received_bytes}"
                )
            if (
                declared_chunks is not None
                and int(declared_chunks) != received_chunks
            ):
                raise ValueError(
                    "PCM total chunk mismatch: "
                    f"declared={declared_chunks}, received={received_chunks}"
                )
            ended = {
                **deepcopy(active),
                **deepcopy(metadata),
                "type": "pcm_stream_end",
                "total_bytes": received_bytes,
                "total_chunks": received_chunks,
                "ended_monotonic_ns": time.monotonic_ns(),
                "timestamp": time.time(),
            }
            self._active = None
            self._latest = deepcopy(ended)
            subscribers = tuple(self._subscribers)
        self._publish_to(subscribers, "end", ended, None)
        return ended

    def cancel(
        self,
        reason: str,
        *,
        stream_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            if self._active is None:
                return None
            if stream_id and str(self._active["stream_id"]) != str(stream_id):
                return None
            cancelled = {
                **deepcopy(self._active),
                "type": "pcm_stream_cancel",
                "reason": str(reason),
                "cancelled_monotonic_ns": time.monotonic_ns(),
                "timestamp": time.time(),
            }
            self._active = None
            self._latest = deepcopy(cancelled)
            subscribers = tuple(self._subscribers)
        self._publish_to(subscribers, "cancel", cancelled, None)
        return cancelled

    def subscribe(self, subscriber: StreamSubscriber) -> Callable[[], None]:
        with self._lock:
            self._subscribers.add(subscriber)

        def unsubscribe() -> None:
            with self._lock:
                self._subscribers.discard(subscriber)

        return unsubscribe

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "connected_clients": len(self._subscribers),
                "active": deepcopy(self._active),
                "latest": deepcopy(self._latest),
            }

    def _require_active(
        self,
        stream_id: str,
        utterance_id: str,
        generation_id: int,
        audio_version: int,
    ) -> dict[str, Any]:
        if self._active is None:
            raise ValueError("no active PCM stream")
        expected = (
            str(self._active.get("stream_id", "")),
            str(self._active.get("utterance_id", "")),
            int(self._active.get("generation_id", 0)),
            int(self._active.get("audio_version", 0)),
        )
        received = (
            str(stream_id),
            str(utterance_id),
            int(generation_id),
            int(audio_version),
        )
        if received != expected:
            raise ValueError(
                "stale PCM stream identity: "
                f"expected={expected}, received={received}"
            )
        return self._active

    @staticmethod
    def _publish_to(
        subscribers: tuple[StreamSubscriber, ...],
        kind: str,
        metadata: dict[str, Any],
        pcm: bytes | None,
    ) -> None:
        for subscriber in subscribers:
            subscriber(kind, deepcopy(metadata), pcm)
