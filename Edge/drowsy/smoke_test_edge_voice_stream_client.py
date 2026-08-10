#!/usr/bin/env python3
"""Exercise the exact Orin VoiceStreamClient against a gateway socket."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path


EDGE_ROOT = Path(
    os.environ.get("ILONA_EDGE_VOICE_ROOT", "/home/orin/edge2server")
)
sys.path.insert(0, str(EDGE_ROOT))

from voice_stream_client import VoiceStreamClient  # noqa: E402


def wait_until(predicate, timeout_sec: float) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def main() -> int:
    url = os.environ.get(
        "VOICE_STREAM_TEST_URL",
        "ws://127.0.0.1:8765/ws/voice-stream",
    )
    events: list[dict] = []
    replies: list[tuple[bytes, dict]] = []
    reply_ready = threading.Event()

    def on_event(event: dict) -> None:
        events.append(event)

    def on_reply(wav_bytes: bytes, metadata: dict) -> None:
        replies.append((bytes(wav_bytes), dict(metadata)))
        reply_ready.set()

    client = VoiceStreamClient(
        url,
        on_event=on_event,
        on_reply=on_reply,
        frame_ms=20,
    )
    client.start()
    try:
        if not wait_until(lambda: client.ready, 5.0):
            raise RuntimeError(
                "VoiceStreamClient did not receive session_ready"
            )

        utterance_id = uuid.uuid4().hex
        common = {
            "utterance_id": utterance_id,
            "generation_id": 1,
            "audio_version": 0,
        }
        if not client.send_event(
            {
                "type": "utterance_started",
                **common,
                "sample_rate": 16000,
                "channels": 1,
                "sample_format": "s16le",
                "frame_ms": 20,
            }
        ):
            raise RuntimeError("failed to queue utterance_started")
        pcm = b"\x08\x00" * 320
        for sequence in range(12):
            if not client.send_audio(
                **common,
                sequence=sequence,
                captured_monotonic_ns=time.monotonic_ns(),
                pcm=pcm,
            ):
                raise RuntimeError(f"failed to queue PCM sequence {sequence}")
        endpoint = {
            **common,
            "commit_sequence": 11,
            "last_sequence": 6,
        }
        client.send_event(
            {
                "type": "soft_endpoint",
                **endpoint,
                "actual_silence_ms": 100,
            }
        )
        time.sleep(0.15)
        if replies:
            raise RuntimeError("gateway released audio before hard endpoint")
        client.send_event(
            {
                "type": "hard_endpoint",
                **endpoint,
                "actual_silence_ms": 600,
            }
        )
        if not reply_ready.wait(5.0):
            raise RuntimeError("gateway reply was not received")
        wav_bytes, metadata = replies[0]
        if wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
            raise RuntimeError("reply is not a WAV file")
        event_types = [str(event.get("type")) for event in events]
        required = {
            "voice_stream_connected",
            "session_ready",
            "utterance_accepted",
            "speculative_stt_started",
            "utterance_committed",
            "reply_start",
            "reply_end",
        }
        missing = sorted(required.difference(event_types))
        if missing:
            raise RuntimeError(f"missing client events: {missing}")
        print(
            json.dumps(
                {
                    "ok": True,
                    "url": url,
                    "session_id": client.session_id,
                    "utterance_id": utterance_id,
                    "reply_bytes": len(wav_bytes),
                    "generation_id": metadata.get("generation_id"),
                    "audio_version": metadata.get("audio_version"),
                    "connection_epoch": client.connection_epoch,
                    "events": event_types,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    finally:
        client.stop()


if __name__ == "__main__":
    raise SystemExit(main())
