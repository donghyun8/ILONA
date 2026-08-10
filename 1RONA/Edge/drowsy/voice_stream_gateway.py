#!/usr/bin/env python3
"""Laptop-side WebSocket gateway for speculative streaming voice turns.

Run this on the laptop in front of the existing full-WAV `/voice` service:

    VOICE_UPSTREAM_URL=http://127.0.0.1:8001/voice \
      python voice_stream_gateway.py

The gateway listens on :8000 `/ws/voice-stream`. It receives 20 ms PCM frames,
starts speculative upstream work at a soft endpoint, discards stale generations
when speech resumes, and only releases reply audio after a hard endpoint.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import struct
import time
import urllib.parse
import urllib.request
import uuid
import wave
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect


PROTOCOL_VERSION = 1
AUDIO_MAGIC = b"ILV1"
AUDIO_HEADER = struct.Struct("!4s16s16sIIQQ")
UPSTREAM_URL = os.environ.get(
    "VOICE_UPSTREAM_URL", "http://127.0.0.1:8001/voice"
).strip()
SPECULATIVE_URL = os.environ.get(
    "VOICE_SPECULATIVE_URL", UPSTREAM_URL
).strip()
UPSTREAM_TIMEOUT_SEC = float(os.environ.get("VOICE_UPSTREAM_TIMEOUT_SEC", "30"))
ECHO_MODE = os.environ.get("VOICE_STREAM_ECHO", "0").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
GATEWAY_HOST = os.environ.get("VOICE_STREAM_HOST", "0.0.0.0")
GATEWAY_PORT = int(os.environ.get("VOICE_STREAM_PORT", "8000"))

app = FastAPI(title="ILONA streaming voice gateway")


def decode_audio_frame(payload: bytes) -> dict[str, Any]:
    if len(payload) < AUDIO_HEADER.size:
        raise ValueError("audio frame is shorter than its header")
    (
        magic,
        session_raw,
        utterance_raw,
        generation_id,
        audio_version,
        sequence,
        captured_ns,
    ) = AUDIO_HEADER.unpack(payload[: AUDIO_HEADER.size])
    if magic != AUDIO_MAGIC:
        raise ValueError("invalid audio frame magic")
    return {
        "session_id": uuid.UUID(bytes=session_raw).hex,
        "utterance_id": uuid.UUID(bytes=utterance_raw).hex,
        "generation_id": int(generation_id),
        "audio_version": int(audio_version),
        "sequence": int(sequence),
        "captured_monotonic_ns": int(captured_ns),
        "pcm": payload[AUDIO_HEADER.size :],
    }


def pcm_to_wav(
    pcm: bytes,
    *,
    sample_rate: int,
    channels: int,
    sample_width: int = 2,
) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(sample_width)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm)
    return output.getvalue()


def _multipart(wav_bytes: bytes, filename: str) -> tuple[bytes, str]:
    boundary = "----ilona-stream-" + uuid.uuid4().hex
    output = io.BytesIO()
    output.write(f"--{boundary}\r\n".encode())
    output.write(
        (
            'Content-Disposition: form-data; name="file"; '
            f'filename="{filename}"\r\n'
        ).encode()
    )
    output.write(b"Content-Type: audio/wav\r\n\r\n")
    output.write(wav_bytes)
    output.write(f"\r\n--{boundary}--\r\n".encode())
    return output.getvalue(), f"multipart/form-data; boundary={boundary}"


def request_upstream(
    wav_bytes: bytes,
    *,
    url: str,
    utterance_id: str,
    generation_id: int,
    audio_version: int,
) -> dict[str, Any]:
    """Blocking upstream call, intentionally run through asyncio.to_thread."""

    request_id = uuid.uuid4().hex
    started_ns = time.monotonic_ns()
    if ECHO_MODE or not url:
        return {
            "request_id": request_id,
            "wav_bytes": wav_bytes,
            "content_type": "audio/wav",
            "stt_text": "",
            "lm_text": "",
            "upstream_ttfb_ms": 0.0,
            "upstream_download_ms": 0.0,
            "server_roundtrip_ms": round(
                (time.monotonic_ns() - started_ns) / 1_000_000, 3
            ),
            "server_timing": "gateway_echo;dur=0",
        }
    body, content_type = _multipart(
        wav_bytes,
        f"{utterance_id}_g{generation_id}_v{audio_version}.wav",
    )
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": content_type,
            "Accept": "audio/wav, application/octet-stream",
            "X-Voice-Utterance-Id": utterance_id,
            "X-Voice-Generation-Id": str(generation_id),
            "X-Voice-Audio-Version": str(audio_version),
        },
        method="POST",
    )
    with urllib.request.urlopen(
        request, timeout=UPSTREAM_TIMEOUT_SEC
    ) as response:
        first_byte_ns = time.monotonic_ns()
        response_body = response.read()
        finished_ns = time.monotonic_ns()
        return {
            "request_id": request_id,
            "wav_bytes": response_body,
            "content_type": response.headers.get("Content-Type", ""),
            "stt_text": urllib.parse.unquote(
                response.headers.get("X-STT-Text", "")
            ),
            "lm_text": urllib.parse.unquote(
                response.headers.get("X-LLM-Text", "")
            ),
            "upstream_ttfb_ms": round(
                (first_byte_ns - started_ns) / 1_000_000, 3
            ),
            "upstream_download_ms": round(
                (finished_ns - first_byte_ns) / 1_000_000, 3
            ),
            "server_roundtrip_ms": round(
                (finished_ns - started_ns) / 1_000_000, 3
            ),
            "server_timing": response.headers.get("Server-Timing"),
        }


@dataclass
class UtteranceState:
    utterance_id: str
    generation_id: int
    audio_version: int
    frames: dict[int, bytes] = field(default_factory=dict)
    cancelled: bool = False
    hard_committed: bool = False
    hard_key: tuple[int, int, int] | None = None
    processing_key: tuple[int, int, int] | None = None
    processing_task: asyncio.Task | None = None
    cached_key: tuple[int, int, int] | None = None
    cached_result: dict[str, Any] | None = None
    delivered: bool = False

    def snapshot(self, commit_sequence: int) -> bytes:
        if commit_sequence < 0 or commit_sequence > 10_000:
            raise ValueError(
                f"invalid commit_sequence: {commit_sequence}"
            )
        missing = [
            sequence
            for sequence in range(commit_sequence + 1)
            if sequence not in self.frames
        ]
        if missing:
            preview = ",".join(str(value) for value in missing[:10])
            raise ValueError(
                f"missing {len(missing)} PCM frames before commit "
                f"(first: {preview})"
            )
        return b"".join(
            self.frames[sequence]
            for sequence in sorted(self.frames)
            if sequence <= commit_sequence
        )


class GatewayConnection:
    def __init__(self, websocket: WebSocket):
        self.websocket = websocket
        self.session_id: str | None = None
        self.sample_rate = 16000
        self.channels = 1
        self.sample_format = "s16le"
        self.frame_ms = 20
        self.utterances: dict[str, UtteranceState] = {}
        self.send_lock = asyncio.Lock()
        self.state_lock = asyncio.Lock()

    async def send_json(self, payload: dict[str, Any]) -> None:
        async with self.send_lock:
            await self.websocket.send_json(
                {
                    "protocol_version": PROTOCOL_VERSION,
                    "timestamp": time.time(),
                    **payload,
                }
            )

    async def send_reply(
        self,
        state: UtteranceState,
        result: dict[str, Any],
    ) -> None:
        if state.delivered or state.cancelled:
            return
        key = state.hard_key
        if key is None:
            return
        generation_id, audio_version, _commit_sequence = key
        if (
            generation_id != state.generation_id
            or audio_version != state.audio_version
        ):
            return
        wav_bytes = bytes(result.get("wav_bytes") or b"")
        if not wav_bytes:
            await self.send_json(
                {
                    "type": "error",
                    "stage": "upstream",
                    "utterance_id": state.utterance_id,
                    "generation_id": generation_id,
                    "audio_version": audio_version,
                    "message": "upstream returned no audio",
                }
            )
            return
        state.delivered = True
        common = {
            "session_id": self.session_id,
            "utterance_id": state.utterance_id,
            "generation_id": generation_id,
            "audio_version": audio_version,
            "request_id": result.get("request_id"),
        }
        if result.get("stt_text"):
            await self.send_json(
                {
                    "type": "stt_result",
                    "text": result["stt_text"],
                    **common,
                }
            )
        if result.get("lm_text"):
            await self.send_json(
                {
                    "type": "lm_result",
                    "text": result["lm_text"],
                    **common,
                }
            )
        await self.send_json(
            {
                "type": "tts_first_pcm",
                "bytes_available": len(wav_bytes),
                "source": "buffered_upstream_response",
                "pcm_streaming": False,
                **common,
            }
        )
        metadata = {
            "type": "reply_start",
            "content_type": result.get("content_type", "audio/wav"),
            "bytes": len(wav_bytes),
            "upstream_ttfb_ms": result.get("upstream_ttfb_ms", 0.0),
            "upstream_download_ms": result.get(
                "upstream_download_ms", 0.0
            ),
            "server_roundtrip_ms": result.get(
                "server_roundtrip_ms", 0.0
            ),
            "server_timing": result.get("server_timing"),
            **common,
        }
        async with self.send_lock:
            await self.websocket.send_json(
                {
                    "protocol_version": PROTOCOL_VERSION,
                    "timestamp": time.time(),
                    **metadata,
                }
            )
            for offset in range(0, len(wav_bytes), 16384):
                await self.websocket.send_bytes(
                    wav_bytes[offset : offset + 16384]
                )
            await self.websocket.send_json(
                {
                    "type": "reply_end",
                    "protocol_version": PROTOCOL_VERSION,
                    "timestamp": time.time(),
                    **common,
                    "bytes": len(wav_bytes),
                    "upstream_ttfb_ms": result.get(
                        "upstream_ttfb_ms", 0.0
                    ),
                    "upstream_download_ms": result.get(
                        "upstream_download_ms", 0.0
                    ),
                    "server_roundtrip_ms": result.get(
                        "server_roundtrip_ms", 0.0
                    ),
                    "server_timing": result.get("server_timing"),
                }
            )
        self.utterances.pop(state.utterance_id, None)

    async def handle_control(self, event: dict[str, Any]) -> None:
        event_type = event.get("type")
        if event_type == "session_start":
            self.session_id = str(event["session_id"])
            self.sample_rate = int(event.get("sample_rate", 16000))
            self.channels = int(event.get("channels", 1))
            self.sample_format = str(event.get("sample_format", "s16le"))
            self.frame_ms = int(event.get("frame_ms", 20))
            await self.send_json(
                {
                    "type": "session_ready",
                    "session_id": self.session_id,
                    "sample_rate": self.sample_rate,
                    "frame_ms": self.frame_ms,
                }
            )
            return
        utterance_id = str(event.get("utterance_id", ""))
        if not utterance_id:
            raise ValueError(f"{event_type} is missing utterance_id")
        if event_type == "utterance_started":
            async with self.state_lock:
                old_state = self.utterances.get(utterance_id)
                if old_state and old_state.processing_task:
                    old_state.cancelled = True
                    old_state.processing_task.cancel()
                self.utterances[utterance_id] = UtteranceState(
                    utterance_id=utterance_id,
                    generation_id=int(event["generation_id"]),
                    audio_version=int(event["audio_version"]),
                )
            await self.send_json(
                {
                    "type": "utterance_accepted",
                    "session_id": self.session_id,
                    "utterance_id": utterance_id,
                    "generation_id": int(event["generation_id"]),
                    "audio_version": int(event["audio_version"]),
                }
            )
            return
        state = self.utterances.get(utterance_id)
        if state is None:
            raise ValueError(f"unknown utterance_id: {utterance_id}")
        if event_type == "soft_endpoint_cancelled":
            state.generation_id = int(event["generation_id"])
            state.audio_version = int(event["audio_version"])
            state.cached_key = None
            state.cached_result = None
            if state.processing_task:
                state.processing_task.cancel()
            state.processing_task = None
            state.processing_key = None
            await self.send_json(
                {
                    "type": "speculation_cancelled",
                    "session_id": self.session_id,
                    "utterance_id": utterance_id,
                    "generation_id": state.generation_id,
                    "audio_version": state.audio_version,
                    "cancelled_generation_id": event.get(
                        "cancelled_generation_id"
                    ),
                }
            )
            return
        if event_type == "utterance_cancelled":
            state.cancelled = True
            if state.processing_task:
                state.processing_task.cancel()
            await self.send_json(
                {
                    "type": "utterance_cancelled_ack",
                    "session_id": self.session_id,
                    "utterance_id": utterance_id,
                    "generation_id": event.get("generation_id"),
                    "audio_version": event.get("audio_version"),
                    "reason": event.get("reason"),
                }
            )
            self.utterances.pop(utterance_id, None)
            return
        if event_type not in {"soft_endpoint", "hard_endpoint"}:
            return
        generation_id = int(event["generation_id"])
        audio_version = int(event["audio_version"])
        commit_sequence = int(event["commit_sequence"])
        state.generation_id = generation_id
        state.audio_version = audio_version
        key = (generation_id, audio_version, commit_sequence)
        try:
            pcm = state.snapshot(commit_sequence)
        except ValueError as exc:
            await self.send_json(
                {
                    "type": "error",
                    "stage": "audio_integrity",
                    "session_id": self.session_id,
                    "utterance_id": utterance_id,
                    "generation_id": generation_id,
                    "audio_version": audio_version,
                    "commit_sequence": commit_sequence,
                    "received_frames": len(state.frames),
                    "message": str(exc),
                }
            )
            if event_type == "hard_endpoint":
                state.cancelled = True
                if state.processing_task:
                    state.processing_task.cancel()
                self.utterances.pop(utterance_id, None)
            return
        if event_type == "soft_endpoint":
            await self.send_json(
                {
                    "type": "speculative_stt_started",
                    "session_id": self.session_id,
                    "utterance_id": utterance_id,
                    "generation_id": generation_id,
                    "audio_version": audio_version,
                    "soft_endpoint_ms": event.get("actual_silence_ms"),
                    "commit_sequence": commit_sequence,
                    "pcm_bytes": len(pcm),
                }
            )
            self._start_processing(
                state,
                key,
                pcm,
                url=SPECULATIVE_URL,
                speculative=True,
            )
            return
        state.hard_committed = True
        state.hard_key = key
        await self.send_json(
            {
                "type": "utterance_committed",
                "session_id": self.session_id,
                "utterance_id": utterance_id,
                "generation_id": generation_id,
                "audio_version": audio_version,
                "hard_endpoint_ms": event.get("actual_silence_ms"),
                "commit_sequence": commit_sequence,
                "pcm_bytes": len(pcm),
            }
        )
        if state.cached_key == key and state.cached_result is not None:
            await self.send_reply(state, state.cached_result)
        elif (
            state.processing_key != key
            or state.processing_task is None
            or state.processing_task.done()
        ):
            if state.processing_task:
                state.processing_task.cancel()
            self._start_processing(
                state,
                key,
                pcm,
                url=UPSTREAM_URL,
                speculative=False,
            )

    async def handle_audio(self, payload: bytes) -> None:
        frame = decode_audio_frame(payload)
        if self.session_id is None:
            raise ValueError("session_start is required before audio")
        if self.session_id and frame["session_id"] != self.session_id:
            raise ValueError("audio frame session_id mismatch")
        state = self.utterances.get(frame["utterance_id"])
        if state is None or state.cancelled:
            return
        expected_bytes = (
            self.sample_rate
            * self.frame_ms
            // 1000
            * self.channels
            * 2
        )
        if len(frame["pcm"]) != expected_bytes:
            raise ValueError(
                f"PCM frame length {len(frame['pcm'])} does not match "
                f"expected {expected_bytes}"
            )
        state.frames.setdefault(frame["sequence"], bytes(frame["pcm"]))

    def _start_processing(
        self,
        state: UtteranceState,
        key: tuple[int, int, int],
        pcm: bytes,
        *,
        url: str,
        speculative: bool,
    ) -> None:
        wav_bytes = pcm_to_wav(
            pcm,
            sample_rate=self.sample_rate,
            channels=self.channels,
        )
        state.processing_key = key
        state.processing_task = asyncio.create_task(
            self._process(
                state,
                key,
                wav_bytes,
                url=url,
                speculative=speculative,
            )
        )

    async def _process(
        self,
        state: UtteranceState,
        key: tuple[int, int, int],
        wav_bytes: bytes,
        *,
        url: str,
        speculative: bool,
    ) -> None:
        try:
            request_args = {
                "url": url,
                "utterance_id": state.utterance_id,
                "generation_id": key[0],
                "audio_version": key[1],
            }
            if ECHO_MODE:
                # Keep deterministic tests independent from the event loop's
                # executor lifecycle; production HTTP remains off-loop.
                result = request_upstream(wav_bytes, **request_args)
            else:
                result = await asyncio.to_thread(
                    request_upstream,
                    wav_bytes,
                    **request_args,
                )
        except asyncio.CancelledError:
            return
        except Exception as exc:
            if not state.cancelled and state.generation_id == key[0]:
                await self.send_json(
                    {
                        "type": "error",
                        "stage": (
                            "speculative_upstream"
                            if speculative
                            else "final_upstream"
                        ),
                        "session_id": self.session_id,
                        "utterance_id": state.utterance_id,
                        "generation_id": key[0],
                        "audio_version": key[1],
                        "message": str(exc),
                    }
                )
            return
        if (
            state.cancelled
            or state.generation_id != key[0]
            or state.audio_version != key[1]
        ):
            return
        state.cached_key = key
        state.cached_result = result
        if state.hard_committed and state.hard_key == key:
            await self.send_reply(state, result)
        elif speculative:
            await self.send_json(
                {
                    "type": "speculative_result_ready",
                    "session_id": self.session_id,
                    "utterance_id": state.utterance_id,
                    "generation_id": key[0],
                    "audio_version": key[1],
                    "request_id": result.get("request_id"),
                    "server_roundtrip_ms": result.get(
                        "server_roundtrip_ms"
                    ),
                }
            )

    async def close(self) -> None:
        for state in self.utterances.values():
            state.cancelled = True
            if state.processing_task:
                state.processing_task.cancel()


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "protocol_version": PROTOCOL_VERSION,
        "transport": "websocket_stream",
        "endpoint": "/ws/voice-stream",
        "upstream_url": UPSTREAM_URL,
        "speculative_url": SPECULATIVE_URL,
        "echo_mode": ECHO_MODE,
    }


@app.websocket("/ws/voice-stream")
async def voice_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    connection = GatewayConnection(websocket)
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                await connection.handle_audio(message["bytes"])
            elif message.get("text") is not None:
                event = json.loads(message["text"])
                await connection.handle_control(event)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await connection.send_json(
                {
                    "type": "error",
                    "stage": "protocol",
                    "message": str(exc),
                }
            )
        except Exception:
            pass
    finally:
        await connection.close()


if __name__ == "__main__":
    uvicorn.run(app, host=GATEWAY_HOST, port=GATEWAY_PORT)
