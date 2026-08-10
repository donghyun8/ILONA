#!/usr/bin/env python3
"""Send one saved WAV through the production Orin streaming client."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
import uuid
import wave
from pathlib import Path


EDGE_ROOT = Path("/home/orin/edge2server")
sys.path.insert(0, str(EDGE_ROOT))

from voice_stream_client import VoiceStreamClient  # noqa: E402


def _wait_until(predicate, timeout_sec: float) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def _read_frames(path: Path) -> list[bytes]:
    with wave.open(str(path), "rb") as wav_file:
        properties = (
            wav_file.getframerate(),
            wav_file.getnchannels(),
            wav_file.getsampwidth(),
            wav_file.getcomptype(),
        )
        if properties != (16000, 1, 2, "NONE"):
            raise ValueError(
                "input must be 16kHz mono PCM16 WAV; "
                f"received={properties}"
            )
        pcm = wav_file.readframes(wav_file.getnframes())
    frame_bytes = 320 * 2
    frames = []
    for offset in range(0, len(pcm), frame_bytes):
        frame = pcm[offset : offset + frame_bytes]
        if len(frame) < frame_bytes:
            frame += b"\x00" * (frame_bytes - len(frame))
        frames.append(frame)
    if not frames:
        raise ValueError("input WAV has no PCM frames")
    return frames


def _delta_ms(later_ns: int | None, earlier_ns: int | None) -> float | None:
    if later_ns is None or earlier_ns is None or later_ns < earlier_ns:
        return None
    return round((later_ns - earlier_ns) / 1_000_000, 3)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--url",
        default="ws://70.12.246.33:8000/ws/voice-stream",
    )
    parser.add_argument(
        "--wav",
        type=Path,
        default=Path(
            "/home/orin/edge2server/turns/20260729_043508_sent.wav"
        ),
    )
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    frames = _read_frames(args.wav)
    events: list[dict] = []
    events_lock = threading.Lock()
    reply_ready = threading.Event()
    result: dict = {}

    def on_event(event: dict) -> None:
        with events_lock:
            events.append(dict(event))

    def on_reply(wav_bytes: bytes, metadata: dict) -> None:
        result["reply_received_monotonic_ns"] = time.monotonic_ns()
        result["reply_bytes"] = len(wav_bytes)
        result["reply_sha256"] = hashlib.sha256(wav_bytes).hexdigest()
        result["reply_is_wav"] = bool(
            len(wav_bytes) >= 12
            and wav_bytes[:4] == b"RIFF"
            and wav_bytes[8:12] == b"WAVE"
        )
        result["reply_metadata"] = dict(metadata)
        reply_ready.set()

    client = VoiceStreamClient(
        args.url,
        on_event=on_event,
        on_reply=on_reply,
        frame_ms=20,
    )
    utterance_id = uuid.uuid4().hex
    generation_id = 1
    audio_version = 0
    try:
        client.start()
        if not _wait_until(lambda: client.ready, 8.0):
            raise RuntimeError("session_ready was not received")
        common = {
            "utterance_id": utterance_id,
            "generation_id": generation_id,
            "audio_version": audio_version,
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
            raise RuntimeError("utterance_started was not queued")

        stream_started_ns = time.monotonic_ns()
        last_pcm_ns = None
        for sequence, frame in enumerate(frames):
            target_ns = stream_started_ns + sequence * 20_000_000
            remaining = (target_ns - time.monotonic_ns()) / 1_000_000_000
            if remaining > 0:
                time.sleep(remaining)
            captured_ns = time.monotonic_ns()
            if not client.send_audio(
                **common,
                sequence=sequence,
                captured_monotonic_ns=captured_ns,
                pcm=frame,
            ):
                raise RuntimeError(f"PCM sequence {sequence} was not queued")
            last_pcm_ns = time.monotonic_ns()

        # No trailing silence PCM is transmitted. The server contract measures
        # 100/600ms from the last PCM and requires hard commit_sequence to equal
        # that final transmitted sequence.
        soft_target_ns = int(last_pcm_ns or 0) + 100_000_000
        remaining = (soft_target_ns - time.monotonic_ns()) / 1_000_000_000
        if remaining > 0:
            time.sleep(remaining)
        endpoint = {
            **common,
            "commit_sequence": len(frames) - 1,
            "last_sequence": len(frames) - 1,
        }
        if not client.send_event(
            {
                "type": "soft_endpoint",
                **endpoint,
                "target_silence_ms": 100,
                "actual_silence_ms": 100,
            }
        ):
            raise RuntimeError("soft_endpoint was not queued")

        hard_target_ns = int(last_pcm_ns or 0) + 600_000_000
        remaining = (hard_target_ns - time.monotonic_ns()) / 1_000_000_000
        if remaining > 0:
            time.sleep(remaining)
        hard_sent_ns = time.monotonic_ns()
        if not client.send_event(
            {
                "type": "hard_endpoint",
                **endpoint,
                "target_silence_ms": 600,
                "actual_silence_ms": 600,
            }
        ):
            raise RuntimeError("hard_endpoint was not queued")

        if not reply_ready.wait(args.timeout):
            with events_lock:
                terminal = [
                    event
                    for event in events
                    if event.get("type")
                    in {
                        "error",
                        "audio_integrity",
                        "empty_transcript",
                        "pipeline_failed",
                    }
                ]
            raise RuntimeError(
                f"reply timeout; terminal_events={terminal[-3:]}"
            )

        with events_lock:
            captured_events = list(events)
        first_by_type = {}
        for event in captured_events:
            first_by_type.setdefault(str(event.get("type")), event)
        stt_final = first_by_type.get("stt_final", {})
        first_binary = first_by_type.get(
            "voice_stream_first_binary", {}
        )
        reply_received_ns = result.get("reply_received_monotonic_ns")
        report = {
            "ok": bool(result.get("reply_is_wav")),
            "url": args.url,
            "wav": str(args.wav),
            "source_frames": len(frames),
            "source_duration_ms": len(frames) * 20,
            "session_id": client.session_id,
            "utterance_id": utterance_id,
            "generation_id": generation_id,
            "audio_version": audio_version,
            "commit_sequence": len(frames) - 1,
            "client_timing_ms": {
                "last_pcm_to_stt_final": _delta_ms(
                    stt_final.get("edge_received_monotonic_ns"),
                    last_pcm_ns,
                ),
                "last_pcm_to_first_binary": _delta_ms(
                    first_binary.get("edge_received_monotonic_ns"),
                    last_pcm_ns,
                ),
                "hard_endpoint_to_first_binary": _delta_ms(
                    first_binary.get("edge_received_monotonic_ns"),
                    hard_sent_ns,
                ),
                "last_pcm_to_reply_end": _delta_ms(
                    reply_received_ns,
                    last_pcm_ns,
                ),
            },
            "server_timing_ms": result.get("reply_metadata", {}).get(
                "timing_ms"
            ),
            "stt_text": (
                stt_final.get("text")
                or result.get("reply_metadata", {}).get("stt_text")
            ),
            "llm_text": result.get("reply_metadata", {}).get("llm_text"),
            "reply_bytes": result.get("reply_bytes"),
            "reply_sha256": result.get("reply_sha256"),
            "reply_metadata": result.get("reply_metadata"),
            "event_types": [
                str(event.get("type")) for event in captured_events
            ],
            "timing_events": [
                event
                for event in captured_events
                if event.get("type")
                in {
                    "lm_start",
                    "lm_end",
                    "tts_start",
                    "tts_first_pcm",
                    "tts_end",
                    "reply_start",
                    "reply_end",
                }
            ],
        }
        output = json.dumps(report, ensure_ascii=False, indent=2)
        print(output)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output + "\n", encoding="utf-8")
        return 0 if report["ok"] else 1
    finally:
        client.stop()


if __name__ == "__main__":
    raise SystemExit(main())
