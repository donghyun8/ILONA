#!/usr/bin/env python3
"""Wake word + two-stage VAD + continuous PCM WebSocket capture.

Unlike capture.py/capture_ws.py, audio frames are sent while the user speaks.
100 ms silence emits only a speculative soft endpoint; audio remains open until
600 ms silence commits the utterance or speech resumes and cancels speculation.
"""

from __future__ import annotations

import collections
import json
import math
import os
import queue
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path

import numpy as np
import sounddevice as sd

import capture
from voice_stream_client import VoiceStreamClient
from voice_stream_protocol import (
    AdaptiveSpeechGate,
    EndpointConfig,
    EndpointTracker,
    endpoint_commit_sequence,
)


WS_URL = os.environ.get(
    "ILONA_EDGE_VOICE_WS_URL",
    os.environ.get("WS_URL", ""),
).strip()
STREAM_FRAME_MS = int(os.environ.get("VOICE_STREAM_FRAME_MS", "20"))
STREAM_FRAME_SAMPLES = (
    capture.SAMPLE_RATE * STREAM_FRAME_MS // 1000
)
START_VOICED_MS = int(os.environ.get("START_VOICED_MS", "160"))
START_VOICED_CHUNKS = math.ceil(START_VOICED_MS / STREAM_FRAME_MS)
SOFT_SILENCE_MS = int(os.environ.get("SOFT_ENDPOINT_MS", "100"))
HARD_SILENCE_MS = int(os.environ.get("HARD_ENDPOINT_MS", "600"))
MAX_UTTERANCE_MS = int(os.environ.get("MAX_UTTERANCE_MS", "15000"))
RESUME_VOICED_CHUNKS = int(os.environ.get("RESUME_VOICED_CHUNKS", "3"))
STREAM_QUEUE_SIZE = int(os.environ.get("VOICE_STREAM_QUEUE_SIZE", "4096"))
REPLY_AUDIO_MODES = tuple(
    mode.strip()
    for mode in os.environ.get(
        "VOICE_REPLY_AUDIO_MODES", "wav_complete"
    ).split(",")
    if mode.strip() in {"wav_complete", "pcm_stream"}
) or ("wav_complete",)
PCM_FORWARD_QUEUE_SIZE = int(
    os.environ.get("VOICE_PCM_FORWARD_QUEUE_SIZE", "128")
)
COMMIT_SEQUENCE_MODE = os.environ.get(
    "VOICE_STREAM_COMMIT_SEQUENCE_MODE", "last_frame"
).strip().lower()
if COMMIT_SEQUENCE_MODE not in {"last_frame", "trimmed"}:
    raise ValueError(
        "VOICE_STREAM_COMMIT_SEQUENCE_MODE must be last_frame or trimmed"
    )
SILERO_START_THRESHOLD = float(
    os.environ.get("SILERO_START_THRESHOLD", "0.65")
)
SILERO_CONTINUE_THRESHOLD = float(
    os.environ.get("SILERO_CONTINUE_THRESHOLD", "0.50")
)
SPEECH_RMS_MIN = float(os.environ.get("SPEECH_RMS_MIN", "0.006"))
SPEECH_NOISE_RATIO = float(os.environ.get("SPEECH_NOISE_RATIO", "1.35"))
PREROLL_CHUNKS = max(START_VOICED_CHUNKS + 5, 12)
# 시동어("헤이 자비스")를 요구하지 않고 항상 듣는 모드.
# 시연·테스트에서는 매번 시동어를 부르는 것이 방해가 되므로 자유 대화 턴으로
# 돌린다. WAKE 상태로 떨어질 때마다 즉시 LISTEN 으로 되돌린다.
NO_WAKE = os.environ.get("ILONA_VOICE_NO_WAKE", "0").strip().lower() not in (
    "",
    "0",
    "false",
    "no",
)

# 자동 재청취 실패 시 백오프. 음성 서버가 끊긴 동안 매 청크마다 재시도하면
# 로그가 폭주하고 CPU 를 먹는다.
NO_WAKE_RETRY_CHUNKS = max(1, int(1000 / STREAM_FRAME_MS))  # 약 1초

# PAUSED 에서 빠져나오지 못했을 때의 안전장치.
#
# Orin 은 인형이 말하는 동안 마이크를 끄고(pause), 재생이 끝나면 후속 청취로
# 되살린다. 그 되살리는 경로가 어떤 이유로든 안 돌면 마이크가 영영 죽는다.
# 시연 중에 그러면 대화가 통째로 멈춘다 - 에코보다 나쁘다.
#
# 정상적인 pause 구간은 길어야 재생 길이(경고 3초, 응답 5~8초)이므로,
# 그보다 넉넉히 긴 20초를 넘기면 뭔가 잘못된 것으로 보고 스스로 복귀한다.
NO_WAKE_PAUSE_WATCHDOG_CHUNKS = max(1, int(20000 / STREAM_FRAME_MS))

LISTEN_TIMEOUT_CHUNKS = math.ceil(
    capture.LISTEN_TIMEOUT_MS / STREAM_FRAME_MS
)
CONTROL_FILE = os.environ.get("ILONA_EDGE_VOICE_CONTROL_FILE", "").strip()
CONTROL_TOKEN = os.environ.get(
    "ILONA_EDGE_VOICE_CONTROL_TOKEN", ""
).strip()
_pending_drowsiness_context: dict | None = None
_pending_intervention_request: dict | None = None
# 마지막으로 수락된 pause 가 "인형 재생 중 에코 방지" 인지 여부.
# True 면 재생 중인 응답 스트림을 취소하지 않는다. 경고 선점 pause 는 False.
_pending_pause_keep_playback: bool = False


def _emit(event: dict) -> None:
    payload = dict(event)
    event_type = str(payload.pop("type", "voice_stream_event"))
    capture.emit_event(event_type, **payload)


def _consume_authenticated_control(signal_action: str | None) -> str | None:
    global _pending_drowsiness_context
    global _pending_intervention_request
    global _pending_pause_keep_playback
    if signal_action is None:
        return None
    if not CONTROL_FILE or not CONTROL_TOKEN:
        # Preserve standalone capture_stream.py operation. The supervised Orin
        # path always supplies both values and therefore uses authentication.
        # 메타데이터가 없으니 보수적으로 - pause 는 항상 취소 동작(구 동작).
        _pending_pause_keep_playback = False
        return signal_action
    control_path = Path(CONTROL_FILE)
    try:
        command = json.loads(control_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _emit(
            {
                "type": "voice_control_ignored",
                "signal_action": signal_action,
                "reason": "missing_or_invalid_control_command",
                "error_type": type(exc).__name__,
            }
        )
        return None
    finally:
        try:
            control_path.unlink(missing_ok=True)
        except OSError:
            pass
    issued_ns = int(command.get("issued_monotonic_ns", 0))
    age_ms = (
        (time.monotonic_ns() - issued_ns) / 1_000_000
        if issued_ns > 0
        else float("inf")
    )
    try:
        target_pid = int(command.get("target_pid", -1))
    except (TypeError, ValueError):
        target_pid = -1
    command_action = str(command.get("action") or "")
    action_allowed = command_action == signal_action or (
        signal_action == "listen" and command_action == "intervention"
    )
    checks = {
        "token": command.get("token") == CONTROL_TOKEN,
        "action": action_allowed,
        "target_pid": target_pid == os.getpid(),
        "fresh": 0.0 <= age_ms <= 5000.0,
    }
    if not all(checks.values()):
        _emit(
            {
                "type": "voice_control_ignored",
                "signal_action": signal_action,
                "reason": "control_authentication_failed",
                "checks": checks,
                "command_sequence": command.get("sequence"),
                "command_age_ms": round(age_ms, 3),
            }
        )
        return None
    _emit(
        {
            "type": "voice_control_accepted",
            "action": command_action,
            "signal_action": signal_action,
            "command_sequence": command.get("sequence"),
            "command_age_ms": round(age_ms, 3),
            "drowsiness_context": command.get("drowsiness_context"),
            "keep_playback": bool(command.get("keep_playback")),
        }
    )
    # pause 가 아닌 컨트롤이 오면 초기화된다. pause 직후 같은 루프 반복에서만
    # 읽히므로 상태가 오래 남지 않는다.
    _pending_pause_keep_playback = (
        command_action == "pause" and bool(command.get("keep_playback"))
    )
    if command_action == "intervention":
        context = command.get("drowsiness_context")
        _pending_intervention_request = (
            dict(context) if isinstance(context, dict) else None
        )
        _pending_drowsiness_context = None
    elif command_action == "listen":
        context = command.get("drowsiness_context")
        _pending_drowsiness_context = (
            dict(context) if isinstance(context, dict) else None
        )
    elif command_action == "wake":
        # 맥락을 무조건 지우면 안 된다. wake 이후 웨이크워드로 시작된 발화가
        # drowsiness_context 없이 서버로 나가고, 서버는 management_active/
        # recovery_state를 못 받아 졸음 단계만으로 판정한다(서버 점검 2026-08-06:
        # "management_active=None"). Orin이 wake에 최신 맥락을 실어 보내므로
        # 그것으로 갱신하고, 없을 때만 비운다.
        context = command.get("drowsiness_context")
        _pending_drowsiness_context = (
            dict(context) if isinstance(context, dict) else None
        )
        _pending_intervention_request = None
    return command_action


class PcmReplyForwarder:
    """Bounded, ordered loopback forwarding that never blocks server receive."""

    def __init__(self, queue_size: int = PCM_FORWARD_QUEUE_SIZE):
        self._queue: queue.Queue[tuple[str, dict, bytes | None]] = queue.Queue(
            maxsize=max(4, int(queue_size))
        )
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="pcm-reply-forwarder",
            daemon=True,
        )
        self._failed_streams: set[str] = set()
        self._thread.start()

    def submit(
        self,
        kind: str,
        payload: dict,
        pcm: bytes | None = None,
    ) -> bool:
        stream_id = str(payload.get("stream_id", ""))
        if stream_id in self._failed_streams and kind != "cancel":
            return False
        try:
            self._queue.put_nowait((kind, dict(payload), pcm))
            return True
        except queue.Full:
            self._failed_streams.add(stream_id)
            while True:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            try:
                self._queue.put_nowait(
                    (
                        "cancel",
                        {
                            **dict(payload),
                            "reason": "edge_pcm_forward_queue_overflow",
                        },
                        None,
                    )
                )
            except queue.Full:
                pass
            _emit(
                {
                    "type": "voice_pcm_forward_queue_overflow",
                    "stream_id": stream_id,
                    "queue_size": self._queue.maxsize,
                    "failed_kind": kind,
                }
            )
            return False

    def stop(self) -> None:
        self._stop.set()
        try:
            self._queue.put_nowait(("_stop", {}, None))
        except queue.Full:
            pass
        self._thread.join(timeout=3)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                kind, payload, pcm = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if kind == "_stop":
                return
            stream_id = str(payload.get("stream_id", ""))
            if stream_id in self._failed_streams and kind != "cancel":
                continue
            if kind == "chunk":
                ok = capture.forward_pcm_stream_chunk(
                    pcm or b"",
                    stream_id=stream_id,
                    sequence=payload["sequence"],
                    utterance_id=payload["utterance_id"],
                    generation_id=payload["generation_id"],
                    audio_version=payload["audio_version"],
                )
            else:
                ok = capture.forward_pcm_stream_control(kind, payload)
            if ok:
                continue
            self._failed_streams.add(stream_id)
            _emit(
                {
                    "type": "voice_pcm_forward_failed",
                    "stream_id": stream_id,
                    "failed_kind": kind,
                    "sequence": payload.get("sequence"),
                }
            )
            if kind != "cancel":
                capture.forward_pcm_stream_control(
                    "cancel",
                    {
                        "stream_id": stream_id,
                        "utterance_id": payload.get("utterance_id"),
                        "generation_id": payload.get("generation_id"),
                        "audio_version": payload.get("audio_version"),
                        "reason": f"edge_forward_{kind}_failed",
                    },
                )


class StreamingCapture:
    def __init__(self):
        self.endpoint_config = EndpointConfig(
            chunk_ms=STREAM_FRAME_MS,
            soft_silence_ms=SOFT_SILENCE_MS,
            hard_silence_ms=HARD_SILENCE_MS,
            start_voiced_chunks=START_VOICED_CHUNKS,
            resume_voiced_chunks=RESUME_VOICED_CHUNKS,
            max_utterance_ms=MAX_UTTERANCE_MS,
        )
        self.endpoint = EndpointTracker(self.endpoint_config)
        self.gate = AdaptiveSpeechGate(
            start_probability=SILERO_START_THRESHOLD,
            continue_probability=SILERO_CONTINUE_THRESHOLD,
            min_rms=SPEECH_RMS_MIN,
            noise_ratio=SPEECH_NOISE_RATIO,
        )
        self._pending_lock = threading.Lock()
        self._pending_remote: dict[str, dict] = {}
        self._pcm_reply_lock = threading.Lock()
        self._pcm_replies: dict[str, dict] = {}
        self.pcm_forwarder = PcmReplyForwarder()
        self.transport = VoiceStreamClient(
            WS_URL,
            on_event=self._on_transport_event,
            on_reply=self._on_reply,
            on_reply_start=self._on_pcm_reply_start,
            on_reply_chunk=self._on_pcm_reply_chunk,
            on_reply_end=self._on_pcm_reply_end,
            reply_audio_modes=REPLY_AUDIO_MODES,
            sample_rate=capture.SAMPLE_RATE,
            channels=capture.CHANNELS,
            sample_format="s16le",
            frame_ms=STREAM_FRAME_MS,
            queue_size=STREAM_QUEUE_SIZE,
        )
        self.active_utterance_id: str | None = None
        self.active_generation_id = 0
        self.active_audio_version = 0
        self.sequence = 0
        self.last_voiced_sequence = 0
        self.last_voiced_monotonic_ns = 0
        self.streamed_pcm_bytes = 0
        self.preroll = collections.deque(maxlen=PREROLL_CHUNKS)
        self.pending_tail: collections.deque[
            tuple[bytes, int, bool]
        ] = collections.deque()
        self.active_transport_epoch: int | None = None
        self.active_transport_ok = False
        self.active_transport_failure_logged = False

    def request_intervention(self, context: dict) -> dict:
        """Ask the server to generate a warning without an STT input turn.

        `request_kind` selects the wire message. "rest_stop_alert" carries the
        EC2 rest-area fields so the server can name the stop and its ETA;
        anything else uses the generic `intervention_request` contract.
        """
        request = dict(context or {})
        request_id = str(request.get("request_id") or uuid.uuid4().hex)
        request_kind = str(request.get("request_kind") or "intervention")
        if request_kind == "rest_stop_alert":
            message_type = "rest_stop_alert"
            capability_ok = self.transport.rest_stop_alert_supported
            unsupported_reason = "server_rest_stop_alert_not_supported"
        else:
            request_kind = "intervention"
            message_type = "intervention_request"
            capability_ok = self.transport.intervention_request_supported
            unsupported_reason = "server_intervention_request_not_supported"
        generation_id = int(
            request.get("action_generation_id")
            or request.get("generation_id")
            or 0
        )
        audio_version = int(request.get("audio_version") or 0)
        now_ns = time.monotonic_ns()
        if not self.transport.ready:
            result = {
                "ok": False,
                "request_kind": request_kind,
                "request_id": request_id,
                "reason": "voice_server_disconnected",
            }
            _emit({"type": "voice_intervention_request_failed", **result})
            return result
        if not capability_ok:
            result = {
                "ok": False,
                "request_kind": request_kind,
                "request_id": request_id,
                "reason": unsupported_reason,
            }
            _emit({"type": "voice_intervention_request_failed", **result})
            return result

        # A proactive intervention owns the voice output lane. Any obsolete
        # speculative/committed turn is cancelled before the new request.
        self.cancel_active(
            "proactive_intervention_requested",
            include_committed=True,
        )
        pending = {
            "generation_id": generation_id,
            "audio_version": audio_version,
            "utterance_end_monotonic_ns": now_ns,
            "vad_end_confirmation_ms": 0.0,
            "hard_endpoint_monotonic_ns": now_ns,
            "soft_endpoint_to_request_ms": 0.0,
            "request_kind": request_kind,
            "request_id": request_id,
            "management_session_id": request.get(
                "management_session_id"
            ),
            "action_generation_id": request.get(
                "action_generation_id"
            ),
            "intervention_index": request.get("intervention_index"),
            "required_action": request.get("required_action"),
            "audio_level": request.get("audio_level"),
            "fallback_audio_level": request.get(
                "fallback_audio_level"
            ),
        }
        with self._pending_lock:
            self._pending_remote[request_id] = pending
        event = {
            "type": message_type,
            "request_kind": request_kind,
            "request_id": request_id,
            "utterance_id": request_id,
            "generation_id": generation_id,
            "audio_version": audio_version,
            "drowsiness_context": request,
            "required_action": request.get("required_action"),
            "speech_constraints": request.get("speech_constraints"),
        }
        if request_kind == "rest_stop_alert":
            # The server reads the rest area from the top level, `rest_area`,
            # or `place`. Send the raw EC2 record plus the normalised shape so
            # either reader works.
            rest_area = request.get("rest_area")
            if isinstance(rest_area, dict):
                event["rest_area"] = deepcopy(rest_area)
            raw_place = request.get("rest_place")
            if isinstance(raw_place, dict):
                event["place"] = deepcopy(raw_place)
                for key, value in raw_place.items():
                    if key not in event:
                        event[key] = deepcopy(value)
        sent = self.transport.send_event(event)
        if not sent:
            with self._pending_lock:
                self._pending_remote.pop(request_id, None)
        result = {
            "ok": sent,
            "request_kind": request_kind,
            "request_id": request_id,
            "generation_id": generation_id,
            "audio_version": audio_version,
            "required_action": request.get("required_action"),
            "reason": None if sent else "request_not_sent",
        }
        _emit(
            {
                "type": (
                    "voice_intervention_request_sent"
                    if sent
                    else "voice_intervention_request_failed"
                ),
                **result,
            }
        )
        return result

    def _on_pcm_reply_start(self, metadata: dict) -> None:
        utterance_id = str(metadata.get("utterance_id", ""))
        with self._pending_lock:
            timing = deepcopy(self._pending_remote.get(utterance_id))
        if timing is None:
            _emit(
                {
                    "type": "voice_stream_reply_without_active_utterance",
                    "stage": "reply_start",
                    "utterance_id": utterance_id,
                }
            )
            return
        stream_id = str(
            metadata.get("reply_id")
            or metadata.get("request_id")
            or f"{utterance_id}-{uuid.uuid4().hex[:8]}"
        )
        trace_id = str(
            metadata.get("request_id")
            or metadata.get("trace_id")
            or utterance_id
        )
        payload = {
            **metadata,
            **timing,
            "type": "pcm_stream_start",
            "stream_id": stream_id,
            "trace_id": trace_id,
            "sample_rate": int(metadata.get("sample_rate", 32000)),
            "channels": int(metadata.get("channels", 1)),
            "sample_format": str(metadata.get("sample_format", "s16le")),
            "edge_reply_start_monotonic_ns": time.monotonic_ns(),
        }
        # Bind this trace to the active Orin conversation before the async PCM
        # start POST can create its phone event. This preserves multi-turn
        # continuation without putting conversation state on the voice server.
        _emit(
            {
                "type": "voice_pcm_trace_bound",
                "trace_id": trace_id,
                "utterance_id": utterance_id,
                "utterance_end_monotonic_ns": timing.get(
                    "utterance_end_monotonic_ns"
                ),
                "vad_end_confirmation_ms": timing.get(
                    "vad_end_confirmation_ms"
                ),
                "end_to_request_start_ms": timing.get(
                    "soft_endpoint_to_request_ms", 0.0
                ),
                "server_timing": metadata.get("timing_ms"),
                "hard_endpoint_to_stt_final_ms": (
                    metadata.get("timing_ms", {}).get(
                        "hard_endpoint_to_stt_final"
                    )
                    if isinstance(metadata.get("timing_ms"), dict)
                    else None
                ),
                "hard_endpoint_to_reply_ms": metadata.get(
                    "hard_endpoint_to_reply_ms"
                ),
                "last_pcm_to_reply_ms": metadata.get(
                    "last_pcm_to_reply_ms"
                ),
            }
        )
        with self._pcm_reply_lock:
            self._pcm_replies[utterance_id] = payload
        accepted = self.pcm_forwarder.submit("start", payload)
        _emit(
            {
                "type": "voice_pcm_reply_started",
                "stream_id": stream_id,
                "trace_id": trace_id,
                "utterance_id": utterance_id,
                "generation_id": metadata.get("generation_id"),
                "audio_version": metadata.get("audio_version"),
                "sample_rate": payload["sample_rate"],
                "phone_forward_queued": accepted,
            }
        )

    def _on_pcm_reply_chunk(
        self,
        pcm: bytes,
        metadata: dict,
        sequence: int,
    ) -> None:
        utterance_id = str(metadata.get("utterance_id", ""))
        with self._pcm_reply_lock:
            active = deepcopy(self._pcm_replies.get(utterance_id))
        if active is None:
            return
        payload = {
            "stream_id": active["stream_id"],
            "trace_id": active["trace_id"],
            "utterance_id": utterance_id,
            "generation_id": int(metadata.get("generation_id", 0)),
            "audio_version": int(metadata.get("audio_version", 0)),
            "sequence": int(sequence),
        }
        if not self.pcm_forwarder.submit("chunk", payload, bytes(pcm)):
            with self._pcm_reply_lock:
                self._pcm_replies.pop(utterance_id, None)

    def _on_pcm_reply_end(self, metadata: dict) -> None:
        utterance_id = str(metadata.get("utterance_id", ""))
        with self._pcm_reply_lock:
            active = self._pcm_replies.pop(utterance_id, None)
        with self._pending_lock:
            timing = self._pending_remote.pop(utterance_id, None)
        if active is None or timing is None:
            return
        payload = {
            **metadata,
            "type": "pcm_stream_end",
            "stream_id": active["stream_id"],
            "trace_id": active["trace_id"],
            "edge_reply_end_monotonic_ns": time.monotonic_ns(),
        }
        accepted = self.pcm_forwarder.submit("end", payload)
        _emit(
            {
                "type": "voice_reply_ready",
                "transport": "websocket_stream_pcm",
                "trace_id": active["trace_id"],
                "session_id": self.transport.session_id,
                "utterance_id": utterance_id,
                "generation_id": metadata.get("generation_id"),
                "audio_version": metadata.get("audio_version"),
                "bytes": metadata.get("received_bytes"),
                "chunks": metadata.get("received_chunks"),
                "phone_forwarded": accepted,
            }
        )

    def _cancel_pcm_reply(self, utterance_id: str, reason: str) -> None:
        with self._pcm_reply_lock:
            active = self._pcm_replies.pop(str(utterance_id), None)
        if active is None:
            return
        self.pcm_forwarder.submit(
            "cancel",
            {
                "stream_id": active["stream_id"],
                "trace_id": active["trace_id"],
                "utterance_id": utterance_id,
                "generation_id": active.get("generation_id"),
                "audio_version": active.get("audio_version"),
                "reason": reason,
            },
        )

    def _on_transport_event(self, event: dict) -> None:
        _emit(event)
        event_type = str(event.get("type", ""))
        error_code = str(
            event.get("code")
            or event.get("error")
            or event.get("stage")
            or (
                event_type
                if event_type
                in {
                    "audio_integrity",
                    "empty_transcript",
                    "pipeline_failed",
                }
                else ""
            )
        )
        should_clear_all = event_type in {
            "voice_stream_connection_failed",
            "voice_stream_disconnected",
            "voice_stream_queue_discarded",
        } or (error_code == "pipeline_failed" and not event.get("utterance_id"))
        failed_utterance_id = (
            str(event.get("utterance_id", ""))
            if (
                event_type == "error"
                or error_code
                in {
                    "audio_integrity",
                    "empty_transcript",
                    "pipeline_failed",
                    "final_upstream",
                    "upstream",
                    "protocol",
                }
            )
            else ""
        )
        if (
            failed_utterance_id
            and failed_utterance_id == self.active_utterance_id
            and error_code in {"audio_integrity", "pipeline_failed"}
        ):
            self._mark_active_transport_failed(error_code)
        with self._pending_lock:
            if should_clear_all:
                failed = list(self._pending_remote.items())
                self._pending_remote.clear()
            elif failed_utterance_id:
                metadata = self._pending_remote.pop(
                    failed_utterance_id, None
                )
                failed = (
                    [(failed_utterance_id, metadata)]
                    if metadata is not None
                    else []
                )
            else:
                failed = []
        for utterance_id, metadata in failed:
            self._cancel_pcm_reply(utterance_id, event_type or error_code)
            _emit(
                {
                    "type": "voice_remote_turn_failed",
                    "transport": "websocket_stream",
                    "session_id": self.transport.session_id,
                    "utterance_id": utterance_id,
                    "generation_id": metadata.get("generation_id"),
                    "audio_version": metadata.get("audio_version"),
                    "reason": event_type,
                    "stage": event.get("stage") or error_code,
                    "error": event.get("message") or error_code,
                    "request_kind": metadata.get("request_kind"),
                    "request_id": metadata.get("request_id"),
                    "management_session_id": metadata.get(
                        "management_session_id"
                    ),
                    "action_generation_id": metadata.get(
                        "action_generation_id"
                    ),
                    "intervention_index": metadata.get(
                        "intervention_index"
                    ),
                    "required_action": metadata.get("required_action"),
                    "audio_level": metadata.get("audio_level"),
                }
            )

    def _on_reply(self, wav_bytes: bytes, metadata: dict) -> None:
        utterance_id = str(metadata.get("utterance_id", ""))
        with self._pending_lock:
            timing = self._pending_remote.pop(utterance_id, None)
        if timing is None:
            _emit(
                {
                    "type": "voice_stream_reply_without_active_utterance",
                    "utterance_id": utterance_id,
                    "bytes": len(wav_bytes),
                }
            )
            return
        response_ns = time.monotonic_ns()
        trace_id = str(
            metadata.get("request_id")
            or metadata.get("trace_id")
            or utterance_id
        )
        server_roundtrip_ms = float(
            metadata.get("server_roundtrip_ms")
            or metadata.get("hard_endpoint_to_reply_ms")
            or 0.0
        )
        timing_ms = metadata.get("timing_ms")
        if not isinstance(timing_ms, dict):
            timing_ms = {}
        hard_to_stt_final_ms = timing_ms.get(
            "hard_endpoint_to_stt_final"
        )
        hard_to_reply_ms = (
            metadata.get("hard_endpoint_to_reply_ms")
            or timing_ms.get("hard_endpoint_to_reply")
        )
        last_pcm_to_reply_ms = (
            metadata.get("last_pcm_to_reply_ms")
            or timing_ms.get("last_pcm_to_reply")
        )
        latency = {
            "trace_id": trace_id,
            "utterance_end_monotonic_ns": timing[
                "utterance_end_monotonic_ns"
            ],
            "vad_end_confirmation_ms": timing[
                "vad_end_confirmation_ms"
            ],
            "preprocess_ms": 0.0,
            "multipart_build_ms": 0.0,
            "end_to_request_start_ms": timing.get(
                "soft_endpoint_to_request_ms", 0.0
            ),
            "http_ttfb_ms": float(metadata.get("upstream_ttfb_ms", 0.0)),
            "http_response_download_ms": float(
                metadata.get("upstream_download_ms", 0.0)
            ),
            "server_roundtrip_ms": server_roundtrip_ms,
            "end_to_server_response_ms": round(
                (
                    response_ns
                    - timing["utterance_end_monotonic_ns"]
                )
                / 1_000_000,
                3,
            ),
            "server_timing": timing_ms or metadata.get("server_timing"),
            "hard_endpoint_to_stt_final_ms": hard_to_stt_final_ms,
            "hard_endpoint_to_reply_ms": hard_to_reply_ms,
            "last_pcm_to_reply_ms": last_pcm_to_reply_ms,
            "request_kind": timing.get("request_kind"),
            "request_id": timing.get("request_id"),
            "management_session_id": timing.get(
                "management_session_id"
            ),
            "action_generation_id": timing.get("action_generation_id"),
            "intervention_index": timing.get("intervention_index"),
            "required_action": timing.get("required_action"),
            "audio_level": timing.get("audio_level"),
        }
        _emit(
            {
                "type": "voice_server_response_received",
                "transport": "websocket_stream",
                "trace_id": trace_id,
                "session_id": self.transport.session_id,
                "utterance_id": utterance_id,
                "generation_id": metadata.get("generation_id"),
                "audio_version": metadata.get("audio_version"),
                "response_bytes": len(wav_bytes),
                "server_roundtrip_ms": server_roundtrip_ms,
                "hard_endpoint_to_stt_final_ms": hard_to_stt_final_ms,
                "hard_endpoint_to_reply_ms": hard_to_reply_ms,
                "last_pcm_to_reply_ms": last_pcm_to_reply_ms,
                "server_timing": timing_ms
                or metadata.get("server_timing"),
                "stt_text": metadata.get("stt_text"),
                "llm_text": metadata.get("llm_text"),
            }
        )
        forwarded = capture.forward_reply(wav_bytes, latency)
        _emit(
            {
                "type": "voice_reply_ready",
                "transport": "websocket_stream",
                "trace_id": trace_id,
                "session_id": self.transport.session_id,
                "utterance_id": utterance_id,
                "generation_id": metadata.get("generation_id"),
                "audio_version": metadata.get("audio_version"),
                "bytes": len(wav_bytes),
                "phone_forwarded": forwarded,
            }
        )

    def cancel_active(self, reason: str, *, include_committed: bool) -> None:
        for event in self.endpoint.cancel(reason):
            event.update(
                {
                    "sequence": self.sequence,
                    "last_sequence": self.last_voiced_sequence,
                }
            )
            if self._active_transport_valid():
                self.transport.send_event(event)
            self._emit_endpoint(event)
        self._clear_active()
        if not include_committed:
            return
        with self._pending_lock:
            pending = list(self._pending_remote.items())
            self._pending_remote.clear()
        for utterance_id, metadata in pending:
            self._cancel_pcm_reply(utterance_id, reason)
            event = {
                "type": "utterance_cancelled",
                "utterance_id": utterance_id,
                "generation_id": metadata["generation_id"],
                "audio_version": metadata["audio_version"],
                "reason": reason,
            }
            self.transport.send_event(event)
            _emit(
                {
                    **event,
                    "type": "voice_generation_cancelled",
                    "session_id": self.transport.session_id,
                }
            )

    def process_listen_chunk(
        self,
        chunk: bytes,
        *,
        vad_probability: float,
        observed_ns: int,
    ) -> list[dict]:
        audio = np.frombuffer(chunk, dtype=np.int16)
        rms = float(
            np.sqrt(np.mean(audio.astype(np.float32) ** 2)) / 32768.0
        )
        was_active = self.endpoint.triggered
        is_speech = self.gate.classify(
            vad_probability,
            rms,
            active=was_active,
        )
        if not was_active:
            self.preroll.append((bytes(chunk), observed_ns, is_speech))
        elif COMMIT_SEQUENCE_MODE == "last_frame":
            # Do not send the tentative endpoint silence. If speech resumes,
            # flush this local tail after soft_endpoint_cancelled using the new
            # generation/version. If hard commits, discard it so the server's
            # last PCM is the actual utterance tail, about 600ms before hard.
            self.pending_tail.append(
                (bytes(chunk), observed_ns, is_speech)
            )
        else:
            self._send_active_frame(chunk, observed_ns, is_speech)

        events = self.endpoint.process(
            is_speech,
            observed_monotonic_ns=observed_ns,
        )
        for event in events:
            event["vad_probability"] = round(float(vad_probability), 6)
            event["rms"] = round(rms, 6)
            event["energy_floor"] = round(self.gate.energy_floor, 6)
            if event["type"] == "utterance_started":
                self._start_utterance(event)
            elif event["type"] == "soft_endpoint_cancelled":
                self.active_generation_id = int(event["generation_id"])
                self.active_audio_version = int(event["audio_version"])
                self._send_endpoint_event(event, observed_ns)
                if COMMIT_SEQUENCE_MODE == "last_frame":
                    self._flush_pending_tail()
            elif event["type"] in {"soft_endpoint", "hard_endpoint"}:
                if (
                    COMMIT_SEQUENCE_MODE == "last_frame"
                    and event["type"] == "hard_endpoint"
                    and event.get("reason") == "max_utterance"
                ):
                    self._flush_pending_tail()
                self._send_endpoint_event(event, observed_ns)
                if event["type"] == "hard_endpoint":
                    self.pending_tail.clear()
                    self._finish_utterance(event, observed_ns)
            self._emit_endpoint(event)
        if (
            COMMIT_SEQUENCE_MODE == "last_frame"
            and was_active
            and not events
            and is_speech
            and not self.endpoint.soft_active
        ):
            # A sub-100ms pause was not a soft endpoint. Preserve it and the
            # resumed speech in the same generation.
            self._flush_pending_tail()
        return events

    def observe_background(self, chunk: bytes) -> None:
        audio = np.frombuffer(chunk, dtype=np.int16)
        rms = float(
            np.sqrt(np.mean(audio.astype(np.float32) ** 2)) / 32768.0
        )
        self.gate.observe_background(rms)

    def _start_utterance(self, event: dict) -> None:
        global _pending_drowsiness_context
        self.active_utterance_id = str(event["utterance_id"])
        self.active_generation_id = int(event["generation_id"])
        self.active_audio_version = int(event["audio_version"])
        self.sequence = 0
        self.last_voiced_sequence = 0
        self.last_voiced_monotonic_ns = int(
            event["observed_monotonic_ns"]
        )
        self.streamed_pcm_bytes = 0
        self.pending_tail.clear()
        self.active_transport_epoch = (
            self.transport.connection_epoch
            if self.transport.ready
            else None
        )
        self.active_transport_ok = self.active_transport_epoch is not None
        self.active_transport_failure_logged = False
        start_event = {
            **event,
            "type": "utterance_started",
            "sample_rate": capture.SAMPLE_RATE,
            "channels": capture.CHANNELS,
            "sample_format": "s16le",
            "frame_ms": STREAM_FRAME_MS,
            "vad_frame_ms": capture.CHUNK_MS,
        }
        if _pending_drowsiness_context is not None:
            context = dict(_pending_drowsiness_context)
            start_event["drowsiness_context"] = context
            event["drowsiness_context"] = context
        if not self.active_transport_ok or not self.transport.send_event(
            start_event
        ):
            self._mark_active_transport_failed("utterance_start_not_sent")
        for frame, captured_ns, is_speech in self.preroll:
            self._send_active_frame(frame, captured_ns, is_speech)
        self.preroll.clear()

    def _send_active_frame(
        self,
        chunk: bytes,
        captured_ns: int,
        is_speech: bool,
    ) -> None:
        if self.active_utterance_id is None:
            return
        if not self._active_transport_valid():
            self._mark_active_transport_failed(
                "server_disconnected_during_utterance"
            )
            return
        sequence = self.sequence
        sent = self.transport.send_audio(
            utterance_id=self.active_utterance_id,
            generation_id=self.active_generation_id,
            audio_version=self.active_audio_version,
            sequence=sequence,
            captured_monotonic_ns=captured_ns,
            pcm=chunk,
        )
        if not sent:
            self._mark_active_transport_failed("audio_frame_not_sent")
            return
        self.sequence += 1
        self.streamed_pcm_bytes += len(chunk)
        if is_speech:
            self.last_voiced_sequence = sequence
            self.last_voiced_monotonic_ns = captured_ns

    def _flush_pending_tail(self) -> None:
        while self.pending_tail:
            frame, captured_ns, is_speech = self.pending_tail.popleft()
            self._send_active_frame(frame, captured_ns, is_speech)

    def _send_endpoint_event(self, event: dict, observed_ns: int) -> None:
        observed_sequence = max(0, self.sequence - 1)
        # last_frame is the real-time STT contract. trimmed keeps compatibility
        # with the old full-WAV speculative gateway.
        commit_sequence = endpoint_commit_sequence(
            mode=COMMIT_SEQUENCE_MODE,
            observed_sequence=observed_sequence,
            last_voiced_sequence=self.last_voiced_sequence,
            trim_padding_chunks=math.ceil(
                capture.VAD_TRIM_PADDING_MS / STREAM_FRAME_MS
            ),
        )
        event.update(
            {
                "sequence": observed_sequence,
                "last_sequence": self.last_voiced_sequence,
                "commit_sequence": commit_sequence,
                "commit_sequence_mode": COMMIT_SEQUENCE_MODE,
                "observed_monotonic_ns": observed_ns,
                "last_voiced_monotonic_ns": self.last_voiced_monotonic_ns,
            }
        )
        if self._active_transport_valid():
            if not self.transport.send_event(event):
                self._mark_active_transport_failed(
                    f"{event.get('type')}_not_sent"
                )
        else:
            self._mark_active_transport_failed(
                f"{event.get('type')}_server_disconnected"
            )

    def _finish_utterance(self, event: dict, observed_ns: int) -> None:
        utterance_id = str(event["utterance_id"])
        endpoint_ms = float(event.get("actual_silence_ms", 0.0))
        duration_sec = self.streamed_pcm_bytes / (
            capture.SAMPLE_RATE * capture.CHANNELS * 2
        )
        transport_ok = self._active_transport_valid()
        if transport_ok:
            with self._pending_lock:
                self._pending_remote[utterance_id] = {
                    "generation_id": int(event["generation_id"]),
                    "audio_version": int(event["audio_version"]),
                    "utterance_end_monotonic_ns": self.last_voiced_monotonic_ns
                    or observed_ns,
                    "vad_end_confirmation_ms": endpoint_ms,
                    "hard_endpoint_monotonic_ns": observed_ns,
                }
        _emit(
            {
                "type": "voice_utterance_captured",
                "transport": "websocket_stream",
                "session_id": self.transport.session_id,
                "utterance_id": utterance_id,
                "generation_id": event["generation_id"],
                "audio_version": event["audio_version"],
                "streamed_pcm_bytes": self.streamed_pcm_bytes,
                "raw_duration_sec": round(duration_sec, 3),
                "duration_sec": round(duration_sec, 3),
                "reason": event.get("reason"),
                "soft_endpoint_ms": SOFT_SILENCE_MS,
                "hard_endpoint_ms": HARD_SILENCE_MS,
                "vad_end_confirmation_ms": endpoint_ms,
                "remote_committed": transport_ok,
            }
        )
        if not transport_ok:
            _emit(
                {
                    "type": "voice_utterance_dropped",
                    "transport": "websocket_stream",
                    "session_id": self.transport.session_id,
                    "utterance_id": utterance_id,
                    "generation_id": event["generation_id"],
                    "audio_version": event["audio_version"],
                    "reason": "voice_server_disconnected_or_stream_incomplete",
                }
            )
        self._clear_active()

    def _active_transport_valid(self) -> bool:
        return bool(
            self.active_transport_ok
            and self.active_transport_epoch is not None
            and self.transport.ready
            and self.transport.connection_epoch
            == self.active_transport_epoch
        )

    def _mark_active_transport_failed(self, reason: str) -> None:
        self.active_transport_ok = False
        if self.active_transport_failure_logged:
            return
        self.active_transport_failure_logged = True
        _emit(
            {
                "type": "voice_stream_utterance_transport_failed",
                "transport": "websocket_stream",
                "session_id": self.transport.session_id,
                "utterance_id": self.active_utterance_id,
                "generation_id": self.active_generation_id,
                "audio_version": self.active_audio_version,
                "reason": reason,
                "connection_epoch": self.transport.connection_epoch,
                "expected_connection_epoch": self.active_transport_epoch,
            }
        )

    def _emit_endpoint(self, event: dict) -> None:
        local_type = {
            "utterance_started": "voice_recording_started",
            "soft_endpoint": "voice_soft_endpoint",
            "soft_endpoint_cancelled": "voice_soft_endpoint_cancelled",
            "hard_endpoint": "voice_hard_endpoint",
            "utterance_cancelled": "voice_utterance_cancelled",
        }.get(event["type"], f"voice_{event['type']}")
        _emit(
            {
                **event,
                "type": local_type,
                "transport": "websocket_stream",
                "session_id": self.transport.session_id,
            }
        )

    def _clear_active(self) -> None:
        self.active_utterance_id = None
        self.active_generation_id = 0
        self.active_audio_version = 0
        self.sequence = 0
        self.last_voiced_sequence = 0
        self.last_voiced_monotonic_ns = 0
        self.streamed_pcm_bytes = 0
        self.preroll.clear()
        self.pending_tail.clear()
        self.active_transport_epoch = None
        self.active_transport_ok = False
        self.active_transport_failure_logged = False


def main() -> None:
    global _pending_intervention_request
    capture._install_signal_handlers()
    oww, oww_threshold, label = capture.build_oww()
    vad = capture.SileroVAD(capture.find_silero_onnx())
    streaming = StreamingCapture()
    streaming.transport.start()
    audio_q: queue.Queue[bytes] = queue.Queue()

    def callback(indata, _frames, _time_info, status) -> None:
        if status:
            print(f"[오디오 상태] {status}", file=__import__("sys").stderr)
        audio_q.put(bytes(indata))

    state = "WAKE"
    wake_buffer = bytearray()
    vad_buffer = bytearray()
    last_vad_probability = 0.0
    listen_wait_chunks = 0
    last_probe_ns = 0
    no_wake_wait = NO_WAKE_RETRY_CHUNKS  # 첫 청크에서 바로 듣기 시작한다
    paused_chunks = 0

    def enter_wake(message: str) -> None:
        nonlocal state, listen_wait_chunks, last_vad_probability
        state = "WAKE"
        listen_wait_chunks = 0
        wake_buffer.clear()
        vad_buffer.clear()
        last_vad_probability = 0.0
        vad.reset()
        streaming.gate.reset_probability()
        if hasattr(oww, "reset"):
            oww.reset()
        capture.drain(audio_q)
        print(message)

    def enter_listen(source: str) -> bool:
        nonlocal state, listen_wait_chunks, last_vad_probability
        if WS_URL and not streaming.transport.ready:
            _emit(
                {
                    "type": "voice_listen_rejected",
                    "transport": "websocket_stream",
                    "source": source,
                    "reason": "voice_server_disconnected",
                    "server_url": WS_URL,
                }
            )
            enter_wake(
                "음성 서버 연결 없음 — 시동어 대기를 계속합니다."
            )
            return False
        streaming.cancel_active("new_listen", include_committed=False)
        streaming.endpoint.reset()
        streaming.preroll.clear()
        state = "LISTEN"
        listen_wait_chunks = 0
        wake_buffer.clear()
        vad_buffer.clear()
        last_vad_probability = 0.0
        vad.reset()
        streaming.gate.reset_probability()
        capture.drain(audio_q)
        _emit(
            {
                "type": "voice_forced_listen",
                "transport": "websocket_stream",
                "timeout_ms": capture.LISTEN_TIMEOUT_MS,
                "input_device": input_device,
                "soft_endpoint_ms": SOFT_SILENCE_MS,
                "hard_endpoint_ms": HARD_SILENCE_MS,
            }
        )
        return True

    print(
        "마이크 여는 중... "
        f"시동어='{label}', WS={WS_URL or '(미지정)'}, "
        f"soft={SOFT_SILENCE_MS}ms, hard={HARD_SILENCE_MS}ms, "
        f"PCM frame={STREAM_FRAME_MS}ms, VAD frame={capture.CHUNK_MS}ms, "
        f"commit={COMMIT_SEQUENCE_MODE}"
    )
    input_device = capture.resolve_device("INPUT_DEVICE")
    if input_device is not None:
        input_info = sd.query_devices(input_device)
        print(f"입력 장치 선택: {input_device} ({input_info['name']})")

    try:
        with sd.RawInputStream(
            samplerate=capture.SAMPLE_RATE,
            blocksize=STREAM_FRAME_SAMPLES,
            dtype="int16",
            channels=capture.CHANNELS,
            device=input_device,
            callback=callback,
        ):
            _emit(
                {
                    "type": "wake_voice_ready",
                    "pid": os.getpid(),
                    "input_device": input_device,
                    "server_url": WS_URL,
                    "transport": "websocket_stream",
                    "stream_session_id": streaming.transport.session_id,
                    "frame_ms": STREAM_FRAME_MS,
                    "vad_frame_ms": capture.CHUNK_MS,
                    "soft_endpoint_ms": SOFT_SILENCE_MS,
                    "hard_endpoint_ms": HARD_SILENCE_MS,
                    "commit_sequence_mode": COMMIT_SEQUENCE_MODE,
                }
            )
            print(
                "자유 대화 모드 — 그냥 말하세요."
                if NO_WAKE
                else "대기 중 — 시동어를 말하세요."
            )
            while True:
                chunk = audio_q.get()
                observed_ns = time.monotonic_ns()
                signal_action = capture._control_request
                capture._control_request = None
                control = _consume_authenticated_control(signal_action)
                if control == "pause":
                    # pause 는 두 종류다.
                    #   경고 선점        -> 재생 중 응답을 취소해야 한다
                    #   인형 재생 에코 방지 -> 그 응답을 살려야 한다 (keep_playback)
                    # 구분 없이 취소하면 방금 시작한 응답 스트림을 자기 손으로
                    # 끊는다 - pcm_stream 에서 모든 응답이 98ms 만에 무음이
                    # 됐던 원인 (2026-08-08, received_chunks=0).
                    if not _pending_pause_keep_playback:
                        streaming.cancel_active(
                            "warning_preempted_voice",
                            include_committed=True,
                        )
                    state = "PAUSED"
                    wake_buffer.clear()
                    capture.drain(audio_q)
                    _emit(
                        {
                            "type": "wake_voice_paused",
                            "keep_playback": _pending_pause_keep_playback,
                        }
                    )
                elif control == "listen":
                    enter_listen("runtime_control")
                elif control == "intervention":
                    request = dict(_pending_intervention_request or {})
                    _pending_intervention_request = None
                    state = "PAUSED"
                    wake_buffer.clear()
                    vad_buffer.clear()
                    capture.drain(audio_q)
                    streaming.request_intervention(request)
                elif control == "wake":
                    streaming.cancel_active(
                        "return_to_wake",
                        include_committed=True,
                    )
                    enter_wake("대기 중 — 시동어를 말하세요.")
                    _emit({"type": "wake_voice_resumed"})

                if control is not None:
                    # enter_* drains queued pre-control audio. Do not feed the
                    # chunk that merely woke the signal loop into the new state.
                    continue
                if state == "PAUSED":
                    if not NO_WAKE:
                        continue
                    paused_chunks += 1
                    if paused_chunks < NO_WAKE_PAUSE_WATCHDOG_CHUNKS:
                        continue
                    # 되살리는 쪽이 실패했다. 마이크를 죽은 채 두지 않는다.
                    paused_chunks = 0
                    _emit(
                        {
                            "type": "voice_pause_watchdog_fired",
                            "paused_sec": round(
                                NO_WAKE_PAUSE_WATCHDOG_CHUNKS
                                * STREAM_FRAME_MS
                                / 1000.0,
                                1,
                            ),
                        }
                    )
                    enter_listen("pause_watchdog")
                    continue
                paused_chunks = 0
                if state == "WAKE" and NO_WAKE:
                    # 시동어를 기다리지 않는다. 곧바로 다음 발화를 받는다.
                    # enter_listen 이 실패하면(서버 끊김) 그 안에서 enter_wake 로
                    # 되돌아오므로, 매 청크 재시도하지 않도록 간격을 둔다.
                    streaming.observe_background(chunk)
                    no_wake_wait += 1
                    if no_wake_wait >= NO_WAKE_RETRY_CHUNKS:
                        no_wake_wait = 0
                        enter_listen("no_wake_auto")
                    continue

                if state == "WAKE":
                    streaming.observe_background(chunk)
                    wake_buffer.extend(chunk)
                    while len(wake_buffer) >= capture.OWW_CHUNK_BYTES:
                        wake_chunk = bytes(
                            wake_buffer[: capture.OWW_CHUNK_BYTES]
                        )
                        del wake_buffer[: capture.OWW_CHUNK_BYTES]
                        scores = oww.predict(
                            np.frombuffer(wake_chunk, dtype=np.int16)
                        )
                        if scores and max(scores.values()) >= oww_threshold:
                            print("★ 시동어 감지! — 이제 말하세요.")
                            enter_listen("wake_word")
                            break
                    continue

                vad_buffer.extend(chunk)
                while len(vad_buffer) >= capture.SIL_CHUNK_BYTES:
                    vad_chunk = bytes(
                        vad_buffer[: capture.SIL_CHUNK_BYTES]
                    )
                    del vad_buffer[: capture.SIL_CHUNK_BYTES]
                    last_vad_probability = vad.prob(
                        np.frombuffer(vad_chunk, dtype=np.int16)
                    )
                audio = np.frombuffer(chunk, dtype=np.int16)
                probability = last_vad_probability
                listen_wait_chunks += 1
                events = streaming.process_listen_chunk(
                    chunk,
                    vad_probability=probability,
                    observed_ns=observed_ns,
                )
                if observed_ns - last_probe_ns >= capture.LISTEN_PROBE_MS * 1_000_000:
                    last_probe_ns = observed_ns
                    rms = float(
                        np.sqrt(
                            np.mean(audio.astype(np.float32) ** 2)
                        )
                        / 32768.0
                    )
                    _emit(
                        {
                            "type": "voice_listen_probe",
                            "transport": "websocket_stream",
                            "rms": rms,
                            "vad_probability": probability,
                            "speech_energy_floor": streaming.gate.energy_floor,
                            "triggered": streaming.endpoint.triggered,
                            "soft_active": streaming.endpoint.soft_active,
                        }
                    )
                if any(event["type"] == "hard_endpoint" for event in events):
                    enter_wake("대기 중 — 시동어를 말하세요.")
                elif (
                    not streaming.endpoint.triggered
                    and listen_wait_chunks >= LISTEN_TIMEOUT_CHUNKS
                ):
                    _emit(
                        {
                            "type": "voice_listen_timeout",
                            "transport": "websocket_stream",
                            "timeout_ms": capture.LISTEN_TIMEOUT_MS,
                        }
                    )
                    enter_wake(
                        "…발화 없음 — 다시 대기. 시동어를 말하세요."
                    )
    finally:
        streaming.cancel_active("capture_shutdown", include_committed=True)
        streaming.transport.stop()
        streaming.pcm_forwarder.stop()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n종료합니다.")
