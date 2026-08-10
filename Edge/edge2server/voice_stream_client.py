#!/usr/bin/env python3
"""Persistent, non-blocking WebSocket transport for streaming voice frames."""

from __future__ import annotations

import json
import os
import queue
import socket
import threading
import time
import uuid
from copy import deepcopy

from capture_ws import BINARY, CLOSE, TEXT, WSClient
from voice_stream_protocol import PROTOCOL_VERSION, encode_audio_frame


class VoiceStreamClient:
    """Send PCM/control without ever blocking the microphone callback loop."""

    def __init__(
        self,
        url: str,
        *,
        on_event=None,
        on_reply=None,
        on_reply_start=None,
        on_reply_chunk=None,
        on_reply_end=None,
        reply_audio_modes: tuple[str, ...] = ("wav_complete",),
        sample_rate: int = 16000,
        channels: int = 1,
        sample_format: str = "s16le",
        frame_ms: int = 20,
        connect_timeout_sec: float = 3.0,
        # 유휴 연결이 조용히 죽는 것을 막는 WebSocket PING 간격.
        # 실측(2026-08-07, EC2 경유 + 폰 LTE): 15분에 재연결 10회,
        # 그중 7건이 server_disconnected_during_utterance -- 유휴 중 죽어 있다가
        # 발화 시점에 발각된 것이다. 그 턴은 통째로 버려지고 8초 폴백까지 간다.
        keepalive_sec: float = 15.0,
        queue_size: int = 4096,
    ):
        self.url = str(url or "").strip()
        self.on_event = on_event or (lambda _event: None)
        self.on_reply = on_reply or (lambda _wav, _metadata: None)
        self.on_reply_start = on_reply_start or (lambda _metadata: None)
        self.on_reply_chunk = on_reply_chunk or (
            lambda _chunk, _metadata, _sequence: None
        )
        self.on_reply_end = on_reply_end or (lambda _metadata: None)
        modes = tuple(
            mode
            for mode in dict.fromkeys(str(mode).strip() for mode in reply_audio_modes)
            if mode in {"wav_complete", "pcm_stream"}
        )
        self.reply_audio_modes = modes or ("wav_complete",)
        self.selected_reply_audio_mode = "wav_complete"
        self.intervention_request_supported = False
        self.rest_stop_alert_supported = False
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.sample_format = str(sample_format)
        self.frame_ms = int(frame_ms)
        self.connect_timeout_sec = float(connect_timeout_sec)
        self.keepalive_sec = max(
            0.0,
            float(os.environ.get("ILONA_VOICE_WS_KEEPALIVE_SEC", keepalive_sec)),
        )
        self.session_id = uuid.uuid4().hex
        self._queue: queue.Queue[tuple[str, bytes | str]] = queue.Queue(
            maxsize=int(queue_size)
        )
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._ws_lock = threading.Lock()
        self._ws: WSClient | None = None
        self._dropped_items = 0
        self._dropped_disconnected = 0
        self._connection_epoch = 0
        self._latest_versions: dict[str, tuple[int, int]] = {}
        self._cancelled_utterances: set[str] = set()
        self._reply_lock = threading.Lock()
        self._reply_metadata: dict | None = None
        self._reply_bytes = bytearray()
        self._reply_received_bytes = 0
        self._reply_chunk_sequence = 0
        self._reply_discard_reason: str | None = None

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    @property
    def ready(self) -> bool:
        """True only after the server accepts this exact session_id."""
        return self._connected.is_set() and self._ready.is_set()

    @property
    def connection_epoch(self) -> int:
        with self._ws_lock:
            return self._connection_epoch

    def start(self) -> None:
        if not self.url or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="voice-stream-client",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._ready.clear()
        with self._ws_lock:
            ws = self._ws
        if ws:
            ws.close()
        if self._thread:
            self._thread.join(timeout=3)

    def status(self) -> dict:
        return {
            "url": self.url,
            "session_id": self.session_id,
            "connected": self.connected,
            "ready": self.ready,
            "queue_depth": self._queue.qsize(),
            "dropped_items": self._dropped_items,
            "dropped_disconnected": self._dropped_disconnected,
            "connection_epoch": self.connection_epoch,
            "frame_ms": self.frame_ms,
            "protocol_version": PROTOCOL_VERSION,
            "reply_audio_modes": list(self.reply_audio_modes),
            "selected_reply_audio_mode": self.selected_reply_audio_mode,
            "intervention_request_supported": (
                self.intervention_request_supported
            ),
            "rest_stop_alert_supported": self.rest_stop_alert_supported,
        }

    def send_event(self, event: dict) -> bool:
        payload = {
            "protocol_version": PROTOCOL_VERSION,
            "session_id": self.session_id,
            "timestamp": time.time(),
            **deepcopy(event),
        }
        utterance_id = payload.get("utterance_id")
        if utterance_id:
            self._latest_versions[str(utterance_id)] = (
                int(payload.get("generation_id", 0)),
                int(payload.get("audio_version", 0)),
            )
            if payload.get("type") == "utterance_cancelled":
                self._cancelled_utterances.add(str(utterance_id))
            elif payload.get("type") == "utterance_started":
                self._cancelled_utterances.discard(str(utterance_id))
        return self._enqueue(
            "text",
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )

    def send_audio(
        self,
        *,
        utterance_id: str,
        generation_id: int,
        audio_version: int,
        sequence: int,
        captured_monotonic_ns: int,
        pcm: bytes,
    ) -> bool:
        payload = encode_audio_frame(
            session_id=self.session_id,
            utterance_id=utterance_id,
            generation_id=generation_id,
            audio_version=audio_version,
            sequence=sequence,
            captured_monotonic_ns=captured_monotonic_ns,
            pcm=pcm,
        )
        return self._enqueue("binary", payload)

    def _enqueue(self, kind: str, payload: bytes | str) -> bool:
        # PCM is real-time data. Replaying audio captured while the laptop was
        # unreachable can produce a stale reply seconds later, so disconnected
        # data is dropped instead of being retained for the next connection.
        if not self.ready:
            self._dropped_disconnected += 1
            if (
                self._dropped_disconnected == 1
                or self._dropped_disconnected % 100 == 0
            ):
                self._emit_local(
                    {
                        "type": "voice_stream_item_dropped_disconnected",
                        "kind": kind,
                        "reason": (
                            "session_not_ready"
                            if self.connected
                            else "disconnected"
                        ),
                        "dropped_disconnected": self._dropped_disconnected,
                    }
                )
            return False
        try:
            self._queue.put_nowait((kind, payload))
            return True
        except queue.Full:
            self._dropped_items += 1
            if self._dropped_items == 1 or self._dropped_items % 100 == 0:
                self._emit_local(
                    {
                        "type": "voice_stream_queue_overflow",
                        "dropped_items": self._dropped_items,
                        "queue_size": self._queue.maxsize,
                    }
                )
            return False

    def _run(self) -> None:
        backoff = 0.5
        while not self._stop.is_set():
            ws = None
            try:
                ws = WSClient(self.url, timeout=self.connect_timeout_sec)
                self._ready.clear()
                with self._ws_lock:
                    self._ws = ws
                ws.send_text(
                    json.dumps(
                        {
                            "type": "session_start",
                            "protocol_version": PROTOCOL_VERSION,
                            "session_id": self.session_id,
                            "sample_rate": self.sample_rate,
                            "channels": self.channels,
                            "sample_format": self.sample_format,
                            "frame_ms": self.frame_ms,
                            "reply_audio_modes": list(self.reply_audio_modes),
                            "timestamp": time.time(),
                        },
                        separators=(",", ":"),
                    )
                )
                with self._ws_lock:
                    self._connection_epoch += 1
                    connection_epoch = self._connection_epoch
                self._connected.set()
                backoff = 0.5
                self._emit_local(
                    {
                        "type": "voice_stream_connected",
                        "server_url": self.url,
                        "session_id": self.session_id,
                        "connection_epoch": connection_epoch,
                    }
                )
                receiver = threading.Thread(
                    target=self._receive_loop,
                    args=(ws,),
                    name="voice-stream-receiver",
                    daemon=True,
                )
                receiver.start()
                last_sent_at = time.monotonic()
                while (
                    not self._stop.is_set()
                    and self._connected.is_set()
                    and receiver.is_alive()
                ):
                    try:
                        kind, payload = self._queue.get(timeout=0.2)
                    except queue.Empty:
                        # 보낼 것이 없는 구간이 곧 연결이 죽는 구간이다.
                        # 여기서만 ping 을 보내면 발화 중에는 추가 프레임이
                        # 끼지 않는다.
                        if (
                            self.keepalive_sec > 0
                            and time.monotonic() - last_sent_at
                            >= self.keepalive_sec
                        ):
                            try:
                                ws.send_ping()
                                last_sent_at = time.monotonic()
                            except Exception:
                                # 여기서 실패하면 연결이 이미 죽은 것이다.
                                # 바깥 루프가 재연결하도록 흘려보낸다.
                                raise
                        continue
                    if kind == "text":
                        ws.send_text(payload)
                    else:
                        ws.send_binary(payload)
                    last_sent_at = time.monotonic()
            except Exception as exc:
                if not self._stop.is_set():
                    self._emit_local(
                        {
                            "type": "voice_stream_connection_failed",
                            "server_url": self.url,
                            "error_type": type(exc).__name__,
                            "error": str(exc),
                            "retry_sec": backoff,
                        }
                    )
            finally:
                self._ready.clear()
                self._connected.clear()
                discarded = self._discard_queue()
                self._clear_partial_reply()
                with self._ws_lock:
                    if self._ws is ws:
                        self._ws = None
                if ws:
                    ws.close()
                if discarded:
                    self._emit_local(
                        {
                            "type": "voice_stream_queue_discarded",
                            "reason": "connection_closed",
                            "discarded_items": discarded,
                        }
                    )
            if not self._stop.wait(backoff):
                backoff = min(backoff * 2.0, 8.0)

    def _receive_loop(self, ws: WSClient) -> None:
        try:
            while not self._stop.is_set() and self._connected.is_set():
                try:
                    opcode, payload = ws.recv_message(
                        time.monotonic() + 1.0
                    )
                except socket.timeout:
                    continue
                if opcode == CLOSE:
                    # close code 를 버리면 안 된다. 1006(비정상 종료)이면 전송
                    # 구간, 1011 이면 서버 예외, 1000 이면 상대가 정상 종료를
                    # 선언한 것이라 원인 방향이 완전히 갈린다(서버팀 요청
                    # 2026-08-09). 예전에는 그냥 return 해서 아무 기록이 없었다.
                    code = None
                    why = ""
                    if len(payload) >= 2:
                        code = int.from_bytes(payload[:2], "big")
                        why = payload[2:].decode("utf-8", "replace")
                    self._emit_local(
                        {
                            "type": "voice_stream_closed_by_peer",
                            "server_url": self.url,
                            "close_code": code,
                            "close_reason": why or None,
                        }
                    )
                    return
                if opcode == BINARY:
                    self._handle_binary(payload)
                    continue
                if opcode != TEXT:
                    continue
                try:
                    event = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._emit_local(
                        {
                            "type": "voice_stream_protocol_error",
                            "reason": "invalid_json",
                        }
                    )
                    continue
                self._handle_server_event(event)
        except Exception as exc:
            if not self._stop.is_set():
                self._emit_local(
                    {
                        "type": "voice_stream_disconnected",
                        "server_url": self.url,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    }
                )
        finally:
            self._ready.clear()
            self._connected.clear()
            ws.close()

    def _discard_queue(self) -> int:
        discarded = 0
        while True:
            try:
                self._queue.get_nowait()
                discarded += 1
            except queue.Empty:
                return discarded

    def _clear_partial_reply(self) -> None:
        with self._reply_lock:
            self._reply_metadata = None
            self._reply_bytes = bytearray()
            self._reply_received_bytes = 0
            self._reply_chunk_sequence = 0
            self._reply_discard_reason = None

    def _reply_identity_error(self, metadata: dict) -> str | None:
        utterance_id = str(metadata.get("utterance_id", ""))
        if utterance_id in self._cancelled_utterances:
            return "cancelled"
        expected = self._latest_versions.get(utterance_id)
        received = (
            int(metadata.get("generation_id", 0)),
            int(metadata.get("audio_version", 0)),
        )
        if expected is not None and received != expected:
            return "stale"
        return None

    def _handle_binary(self, payload: bytes) -> None:
        callback = None
        first_binary = None
        metadata = None
        sequence = 0
        with self._reply_lock:
            if self._reply_metadata is None:
                self._emit_local(
                    {
                        "type": "voice_stream_protocol_error",
                        "reason": "binary_without_reply_start",
                        "message_bytes": len(payload),
                    }
                )
                return
            metadata = deepcopy(self._reply_metadata)
            sequence = self._reply_chunk_sequence
            self._reply_chunk_sequence += 1
            self._reply_received_bytes += len(payload)
            if sequence == 0:
                first_binary = {
                    "type": "voice_stream_first_binary",
                    "reply_audio_mode": self.selected_reply_audio_mode,
                    "utterance_id": metadata.get("utterance_id"),
                    "generation_id": metadata.get("generation_id"),
                    "audio_version": metadata.get("audio_version"),
                    "message_bytes": len(payload),
                }
            if self._reply_discard_reason is not None:
                pass
            elif self.selected_reply_audio_mode == "pcm_stream":
                callback = self.on_reply_chunk
            else:
                self._reply_bytes.extend(payload)
        if first_binary is not None:
            self._emit_local(first_binary)
        if callback is not None and metadata is not None:
            callback(bytes(payload), metadata, sequence)

    def _handle_server_event(self, event: dict) -> None:
        event_type = event.get("type")
        if event_type == "session_ready":
            received_session_id = str(event.get("session_id", ""))
            if received_session_id != self.session_id:
                self._emit_local(
                    {
                        "type": "voice_stream_protocol_error",
                        "reason": "session_ready_id_mismatch",
                        "expected_session_id": self.session_id,
                        "received_session_id": received_session_id,
                    }
                )
                return
            selected_mode = str(
                event.get("selected_reply_audio_mode")
                or event.get("reply_audio_mode")
                or "wav_complete"
            )
            if selected_mode not in self.reply_audio_modes:
                self._emit_local(
                    {
                        "type": "voice_stream_protocol_error",
                        "reason": "unsupported_selected_reply_audio_mode",
                        "selected_reply_audio_mode": selected_mode,
                        "reply_audio_modes": list(self.reply_audio_modes),
                    }
                )
                return
            self.selected_reply_audio_mode = selected_mode
            self.intervention_request_supported = bool(
                event.get("intervention_request_supported", False)
            )
            self.rest_stop_alert_supported = bool(
                event.get("rest_stop_alert_supported", False)
            )
            self._ready.set()
        elif event_type == "reply_start":
            metadata = deepcopy(event)
            discard_reason = self._reply_identity_error(metadata)
            with self._reply_lock:
                self._reply_metadata = metadata
                self._reply_bytes = bytearray()
                self._reply_received_bytes = 0
                self._reply_chunk_sequence = 0
                self._reply_discard_reason = discard_reason
            if discard_reason is not None:
                self._emit_local(
                    {
                        "type": (
                            "voice_stream_cancelled_reply_discarded"
                            if discard_reason == "cancelled"
                            else "voice_stream_stale_reply_discarded"
                        ),
                        "stage": "reply_start",
                        "utterance_id": metadata.get("utterance_id"),
                        "generation_id": metadata.get("generation_id"),
                        "audio_version": metadata.get("audio_version"),
                    }
                )
            elif self.selected_reply_audio_mode == "pcm_stream":
                content_type = str(metadata.get("content_type", ""))
                if content_type not in {
                    "audio/pcm",
                    "audio/L16",
                    "application/octet-stream",
                }:
                    with self._reply_lock:
                        self._reply_discard_reason = "invalid_content_type"
                    self._emit_local(
                        {
                            "type": "voice_stream_protocol_error",
                            "reason": "pcm_stream_content_type_invalid",
                            "content_type": content_type,
                            "utterance_id": metadata.get("utterance_id"),
                        }
                    )
                else:
                    self.on_reply_start(deepcopy(metadata))
        elif event_type == "reply_end":
            with self._reply_lock:
                metadata = self._reply_metadata
                received_bytes = self._reply_received_bytes
                wav_bytes = (
                    bytes(self._reply_bytes)
                    if self.selected_reply_audio_mode == "wav_complete"
                    else b""
                )
                chunk_count = self._reply_chunk_sequence
                discard_reason = self._reply_discard_reason
                self._reply_metadata = None
                self._reply_bytes = bytearray()
                self._reply_received_bytes = 0
                self._reply_chunk_sequence = 0
                self._reply_discard_reason = None
            if metadata is not None:
                reply_start_bytes = metadata.get("bytes")
                reply_end_bytes = event.get("total_bytes", event.get("bytes"))
                metadata.update(event)
                metadata["received_bytes"] = received_bytes
                metadata["received_chunks"] = chunk_count
                declared_sizes = [
                    int(value)
                    for value in (reply_start_bytes, reply_end_bytes)
                    if isinstance(value, (int, float))
                ]
                if any(size != received_bytes for size in declared_sizes):
                    self._emit_local(
                        {
                            "type": "voice_stream_protocol_error",
                            "reason": "reply_size_mismatch",
                            "utterance_id": metadata.get("utterance_id"),
                            "declared_sizes": declared_sizes,
                            "received_bytes": received_bytes,
                        }
                    )
                    return
                if discard_reason is not None:
                    return
                if self.selected_reply_audio_mode == "pcm_stream":
                    self.on_reply_end(metadata)
                    self._emit_local(event)
                    return
                if len(wav_bytes) < 12 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
                    self._emit_local(
                        {
                            "type": "voice_stream_protocol_error",
                            "reason": "reply_is_not_riff_wave",
                            "utterance_id": metadata.get("utterance_id"),
                            "received_bytes": len(wav_bytes),
                        }
                    )
                    return
                self.on_reply(wav_bytes, metadata)
            else:
                self._emit_local(
                    {
                        "type": "voice_stream_protocol_error",
                        "reason": "reply_end_without_reply_start",
                    }
                )
                return
        self._emit_local(event)

    def _emit_local(self, event: dict) -> None:
        payload = {
            "session_id": self.session_id,
            "timestamp": time.time(),
            "edge_received_monotonic_ns": time.monotonic_ns(),
            **deepcopy(event),
        }
        try:
            self.on_event(payload)
        except Exception:
            # Observation must never terminate the audio transport.
            pass
