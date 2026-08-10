from __future__ import annotations

"""Act as a phone and verify warning playback ACK -> forced LISTEN."""

import asyncio
import json
import time
import urllib.request

import websockets


BASE = "http://127.0.0.1:8000"


def post_warning() -> dict:
    request = urllib.request.Request(
        f"{BASE}/api/orin/debug/level1-warning",
        data=b"",
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def get_status() -> dict:
    with urllib.request.urlopen(f"{BASE}/api/orin/status", timeout=3) as response:
        return json.loads(response.read())


async def main() -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        status = await asyncio.to_thread(get_status)
        if status.get("wake_voice", {}).get("ready"):
            break
        await asyncio.sleep(0.2)
    else:
        raise SystemExit("capture.py did not become ready")

    async with (
        websockets.connect("ws://127.0.0.1:8000/ws/orin") as control,
        websockets.connect("ws://127.0.0.1:8000/ws/audio") as audio,
    ):
        await control.recv()
        ready = json.loads(await audio.recv())
        assert ready["type"] == "audio_ready"
        triggered = await asyncio.to_thread(post_warning)
        metadata = json.loads(await asyncio.wait_for(audio.recv(), timeout=5))
        wav_bytes = await asyncio.wait_for(audio.recv(), timeout=5)
        assert metadata["type"] == "voice_audio"
        assert metadata["kind"] == "level1_warning"
        assert isinstance(wav_bytes, bytes) and wav_bytes[:4] == b"RIFF"

        event_id = int(metadata["event_id"])
        common = {
            "event_id": event_id,
            "kind": metadata["kind"],
            "trace_id": metadata.get("trace_id"),
        }
        await control.send(json.dumps({"type": "audio_received", **common}))
        await control.send(json.dumps({
            "type": "audio_decoded",
            **common,
            "phone_queue_wait_ms": 0,
            "phone_decode_ms": 1,
        }))
        await control.send(json.dumps({
            "type": "audio_ack",
            **common,
            "phone_queue_wait_ms": 0,
            "phone_decode_ms": 1,
            "phone_received_to_play_start_ms": 2,
        }))
        await control.send(json.dumps({
            "type": "audio_ended",
            **common,
            "interrupted": False,
        }))

        deadline = time.monotonic() + 5
        observed: set[str] = set()
        status = {}
        while time.monotonic() < deadline:
            status = await asyncio.to_thread(get_status)
            observed.update(
                str(event.get("type"))
                for event in status.get("recent_events", [])
            )
            if {
                "level1_warning_queued",
                "phone_audio_ended",
                "level1_followup_listen_started",
                "voice_forced_listen",
            }.issubset(observed):
                break
            await asyncio.sleep(0.2)

        required = {
            "level1_warning_queued",
            "phone_audio_ended",
            "level1_followup_listen_started",
            "voice_forced_listen",
        }
        missing = sorted(required - observed)
        result = {
            "ok": not missing,
            "trigger": triggered,
            "audio": {
                "event_id": event_id,
                "bytes": len(wav_bytes),
                "kind": metadata["kind"],
            },
            "observed_events": sorted(observed),
            "missing_events": missing,
            "wake_voice": status.get("wake_voice"),
            "level1_alert": status.get("level1_alert"),
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if missing:
            raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
