from __future__ import annotations

"""Persist one end-to-end latency record per completed voice turn."""

import json
import os
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 3)


class VoiceLatencyTracker:
    """Join edge, Orin and phone milestones without comparing device clocks.

    The edge capture process and Orin runtime share Linux CLOCK_MONOTONIC, so
    their nanosecond timestamps can be subtracted directly. Phone-local
    durations are sent as deltas measured with performance.now(). The final
    total ends when Orin receives the phone's playback-start ACK, and is
    intentionally labelled as ACK-based.
    """

    def __init__(self, log_path: str | Path | None = None):
        self.log_path = Path(
            log_path
            or os.environ.get(
                "ILONA_VOICE_LATENCY_LOG",
                Path(__file__).resolve().parents[2] / "logs" / "voice_latency.jsonl",
            )
        ).expanduser()
        self._lock = threading.Lock()
        self._traces: dict[str, dict[str, Any]] = {}
        self._event_to_trace: dict[int, str] = {}
        self._latest: dict[str, Any] | None = None
        self._last_error: str | None = None

    def note_edge_event(self, payload: dict[str, Any]) -> None:
        trace_id = payload.get("trace_id")
        if not isinstance(trace_id, str) or not trace_id:
            return
        with self._lock:
            trace = self._traces.setdefault(trace_id, {"trace_id": trace_id})
            trace.update(
                {
                    key: value
                    for key, value in payload.items()
                    if key
                    in {
                        "utterance_end_monotonic_ns",
                        "vad_end_confirmation_ms",
                        "preprocess_ms",
                        "multipart_build_ms",
                        "end_to_request_start_ms",
                        "http_ttfb_ms",
                        "http_response_download_ms",
                        "server_roundtrip_ms",
                        "end_to_server_response_ms",
                        "server_timing",
                        "hard_endpoint_to_stt_final_ms",
                        "hard_endpoint_to_reply_ms",
                        "last_pcm_to_reply_ms",
                        "conversation_session_id",
                        "conversation_turn_index",
                    }
                }
            )

    def phone_queued(
        self,
        event_id: int,
        payload: dict[str, Any],
        *,
        now_ns: int | None = None,
    ) -> dict[str, Any] | None:
        trace_id = payload.get("trace_id")
        if not isinstance(trace_id, str) or not trace_id:
            return None
        current_ns = now_ns if now_ns is not None else time.monotonic_ns()
        with self._lock:
            trace = self._traces.setdefault(trace_id, {"trace_id": trace_id})
            trace.update(payload)
            trace["phone_event_id"] = int(event_id)
            trace["orin_phone_queued_monotonic_ns"] = current_ns
            origin_ns = trace.get("utterance_end_monotonic_ns")
            if isinstance(origin_ns, int) and origin_ns <= current_ns:
                trace["end_to_orin_phone_queue_ms"] = round(
                    (current_ns - origin_ns) / 1_000_000.0, 3
                )
            self._event_to_trace[int(event_id)] = trace_id
            return deepcopy(trace)

    def phone_stage(
        self,
        event_id: int,
        stage: str,
        payload: dict[str, Any] | None = None,
        *,
        now_ns: int | None = None,
    ) -> dict[str, Any] | None:
        current_ns = now_ns if now_ns is not None else time.monotonic_ns()
        with self._lock:
            trace_id = self._event_to_trace.get(int(event_id))
            if trace_id is None:
                return None
            trace = self._traces.get(trace_id)
            if trace is None:
                return None
            trace[f"{stage}_ack_monotonic_ns"] = current_ns
            if payload:
                trace.update(payload)
            queued_ns = trace.get("orin_phone_queued_monotonic_ns")
            if isinstance(queued_ns, int) and queued_ns <= current_ns:
                trace[f"orin_queue_to_{stage}_ack_ms"] = round(
                    (current_ns - queued_ns) / 1_000_000.0, 3
                )
            origin_ns = trace.get("utterance_end_monotonic_ns")
            if isinstance(origin_ns, int) and origin_ns <= current_ns:
                trace[f"end_to_{stage}_ack_ms"] = round(
                    (current_ns - origin_ns) / 1_000_000.0, 3
                )
            if stage != "phone_play_started":
                return deepcopy(trace)

            record = self._build_record(trace)
            self._latest = deepcopy(record)
            self._append(record)
            # Keep the event mapping for audio_ended, but bound completed traces.
            if len(self._traces) > 100:
                oldest = next(iter(self._traces))
                self._traces.pop(oldest, None)
            return deepcopy(record)

    def _build_record(self, trace: dict[str, Any]) -> dict[str, Any]:
        end_to_queue = _number(trace.get("end_to_orin_phone_queue_ms"))
        end_to_response = _number(trace.get("end_to_server_response_ms"))
        response_to_orin = (
            round(end_to_queue - end_to_response, 3)
            if end_to_queue is not None
            and end_to_response is not None
            and end_to_queue >= end_to_response
            else None
        )
        stages = {
            "vad_end_confirmation": _number(
                trace.get("vad_end_confirmation_ms")
            ),
            "edge_trim_encode": _number(trace.get("preprocess_ms")),
            "edge_end_to_http_request": _number(
                trace.get("end_to_request_start_ms")
            ),
            "http_request_to_first_response_byte": _number(
                trace.get("http_ttfb_ms")
            ),
            "http_response_download": _number(
                trace.get("http_response_download_ms")
            ),
            "http_total": _number(trace.get("server_roundtrip_ms")),
            "edge_end_to_server_response": end_to_response,
            "edge_response_to_orin_queue": response_to_orin,
            "orin_queue_to_phone_received_ack": _number(
                trace.get("orin_queue_to_phone_received_ack_ms")
            ),
            "phone_queue_wait": _number(trace.get("phone_queue_wait_ms")),
            "phone_decode": _number(trace.get("phone_decode_ms")),
            "phone_received_to_play_start": _number(
                trace.get("phone_received_to_play_start_ms")
            ),
            "edge_end_to_phone_play_start_ack": _number(
                trace.get("end_to_phone_play_started_ack_ms")
            ),
            "server_hard_endpoint_to_stt_final": _number(
                trace.get("hard_endpoint_to_stt_final_ms")
            ),
            "server_hard_endpoint_to_reply": _number(
                trace.get("hard_endpoint_to_reply_ms")
            ),
            "server_last_pcm_to_reply": _number(
                trace.get("last_pcm_to_reply_ms")
            ),
        }
        # Explicit names for the user-visible reference point. Keep the older
        # keys above so existing dashboards and summaries remain compatible.
        last_voice_to_request = stages["edge_end_to_http_request"]
        request_to_first_response = stages[
            "http_request_to_first_response_byte"
        ]
        if stages["server_last_pcm_to_reply"] is not None:
            stages["last_voice_to_first_response"] = stages[
                "server_last_pcm_to_reply"
            ]
        elif (
            last_voice_to_request is not None
            and request_to_first_response is not None
        ):
            stages["last_voice_to_first_response"] = round(
                last_voice_to_request + request_to_first_response,
                3,
            )
        else:
            stages["last_voice_to_first_response"] = None
        stages["last_voice_to_phone_play_start_ack"] = stages[
            "edge_end_to_phone_play_start_ack"
        ]
        return {
            "trace_id": trace["trace_id"],
            "captured_at_epoch": time.time(),
            "reference": "estimated_last_voiced_frame",
            "stages_ms": stages,
            "server_timing": trace.get("server_timing"),
            "phone_event_id": trace.get("phone_event_id"),
            "conversation": {
                "session_id": trace.get("conversation_session_id"),
                "turn_index": trace.get("conversation_turn_index"),
            },
            "notes": {
                "http_request_to_first_response_byte": (
                    "upload + network + server STT/LM/TTS; server timing is "
                    "separable only when the server returns timing metadata"
                ),
                "edge_end_to_phone_play_start_ack": (
                    "measured when Orin receives the phone playback-start ACK; "
                    "includes the ACK return path"
                ),
            },
        }

    def _append(self, record: dict[str, Any]) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as log_file:
                log_file.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._last_error = None
        except OSError as exc:
            self._last_error = str(exc)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "log_path": str(self.log_path),
                "latest": deepcopy(self._latest),
                "error": self._last_error,
            }
