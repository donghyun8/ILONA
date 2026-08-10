from __future__ import annotations

"""Coordinate repeated user -> server -> phone voice turns."""

import json
import os
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from .edge_voice_service import EdgeVoiceProcess

# 발화 커밋 후 이 이벤트들이 오면 "서버가 응답을 시작했다"로 보고 응답 감시를
# 푼다. reply_start 이후는 배달·재생 감시(delivery watchdog, pico 폴백)가
# 이어받으므로 여기서 더 기다릴 이유가 없다. 취소 계열은 턴이 죽은 것이므로
# 타임아웃을 울리면 오탐이다 — 새 발화가 다시 무장한다.
# 감시는 두 단계다. reply_start 로 해제하면 안 된다 - 서버가 시작만 알리고
# 오디오를 못 보낸 채 죽는 경우가 실제로 있다(실측 2026-08-09 19:51:
# llm_result·reply_start 는 왔는데 reply_end 가 없고 15초 뒤 재생 절단).
# 그때 화면은 "서버 처리 중"에서 영원히 멈춘다.
#
#   1단계: 발화 커밋 -> reply_start          (서버가 응답을 시작했나)
#   2단계: reply_start -> 오디오 도착·종료    (실제로 들려줬나)
_REPLY_WATCHDOG_STAGE2_TYPES = frozenset({"reply_start"})

# 여기까지 오면 턴이 끝났거나 죽었다. 어느 쪽이든 더 기다릴 이유가 없다.
_REPLY_WATCHDOG_DISARM_TYPES = frozenset(
    {
        "reply_end",
        "voice_pcm_reply_ended",
        "turn_skipped",
        "voice_generation_cancelled",
        "voice_utterance_cancelled",
    }
)


class ConversationCoordinator:
    def __init__(
        self,
        *,
        edge_voice: EdgeVoiceProcess,
        event_sink: Callable[[dict[str, Any]], dict[str, Any]],
        log_path: str | Path,
        drowsiness_context_provider: (
            Callable[[], dict[str, Any] | None] | None
        ) = None,
    ):
        self.edge_voice = edge_voice
        self.event_sink = event_sink
        self.log_path = Path(log_path).expanduser()
        self.drowsiness_context_provider = drowsiness_context_provider
        self._lock = threading.RLock()
        self._enabled = False
        self._session_id: str | None = None
        self._turn_index = 0
        self._started_at: float | None = None
        self._last_completed: dict[str, Any] | None = None
        self._last_reply_event_id: int | None = None
        self._pending_reply_event_id: int | None = None
        self._retry_timer: threading.Timer | None = None
        self._delivery_timer: threading.Timer | None = None
        self._delivery_event_id: int | None = None
        self._delivery_retry: Callable[[], bool] | None = None
        self.delivery_ack_timeout_sec = 1.0
        # 발화 커밋 -> 서버 응답 시작(reply_start)까지의 상한. 엣지 클라이언트에는
        # 응답 대기 타임아웃이 없어서(2026-08-08 서버팀 질의로 확인), 서버가
        # 응답을 못 만들면 UI 가 "서버 처리 중"에서 영원히 멈춘 것처럼 보였다.
        # 넘으면 사용자에게 알리고 다음 턴 청취로 복귀한다 — 늦게 도착한 응답을
        # 취소하지는 않는다(도착하면 재생된다). 정상 응답 실측 1.1~2.8초(p95)라
        # 12초는 서버가 느린 날에도 넉넉한 여유다. 0 이면 끈다.
        self.reply_timeout_sec = float(
            os.environ.get("ILONA_CONVERSATION_REPLY_TIMEOUT_SEC", "12")
        )
        # reply_start 이후 오디오가 도착할 때까지의 상한. 인형 스트림이 15초
        # 무청크로 만료되므로 그보다 조금 뒤에 울려야 절단을 확인하고 알린다.
        self.reply_audio_timeout_sec = float(
            os.environ.get("ILONA_CONVERSATION_AUDIO_TIMEOUT_SEC", "18")
        )
        self._reply_timer: threading.Timer | None = None
        self._reply_wait_turn: int | None = None
        self._reply_stage = 0
        self._drowsiness_context_override: dict[str, Any] | None = None
        self._last_sent_drowsiness_context: dict[str, Any] | None = None

    def set_drowsiness_context(
        self,
        context: dict[str, Any] | None,
    ) -> dict[str, Any]:
        with self._lock:
            self._drowsiness_context_override = deepcopy(context)
        self._emit(
            "conversation_drowsiness_context_configured",
            mode="test_override" if context is not None else "live",
            drowsiness_context=deepcopy(context),
        )
        return self.status()

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        if enabled:
            return self.start()
        return self.stop()

    def start(self) -> dict[str, Any]:
        voice_status = self.edge_voice.status()
        if not voice_status.get("running"):
            return {
                "ok": False,
                "reason": "edge_voice_process_unavailable",
                "error": voice_status.get("error"),
            }
        if (
            voice_status.get("transport") == "websocket_stream"
            and not voice_status.get("server_connected")
        ):
            return {
                "ok": False,
                "reason": "voice_server_disconnected",
                "server_url": voice_status.get("server_url"),
                "error": voice_status.get("error"),
            }
        with self._lock:
            if self._enabled:
                return {"ok": True, **self.status()}
            self._enabled = True
            self._session_id = uuid.uuid4().hex
            self._turn_index = 1
            self._started_at = time.time()
            self._last_completed = None
            self._last_reply_event_id = None
            self._pending_reply_event_id = None
            delivery_timer = self._delivery_timer
            self._delivery_timer = None
            self._delivery_event_id = None
            self._delivery_retry = None
        if delivery_timer:
            delivery_timer.cancel()
        controlled = self._request_listen()
        if not controlled:
            with self._lock:
                self._enabled = False
            return {"ok": False, "reason": "listen_control_failed"}
        self._emit("conversation_started")
        self._emit("conversation_listen_started", source="button")
        return {"ok": True, **self.status()}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            was_enabled = self._enabled
            self._enabled = False
            self._pending_reply_event_id = None
            timer = self._retry_timer
            self._retry_timer = None
            delivery_timer = self._delivery_timer
            self._delivery_timer = None
            self._delivery_event_id = None
            self._delivery_retry = None
            reply_timer = self._reply_timer
            self._reply_timer = None
            self._reply_wait_turn = None
            self._reply_stage = 0
        if timer:
            timer.cancel()
        if delivery_timer:
            delivery_timer.cancel()
        if reply_timer:
            reply_timer.cancel()
        controlled = self.edge_voice.resume_wake()
        if was_enabled:
            self._emit("conversation_stopped", voice_process_controlled=controlled)
        return {"ok": True, **self.status()}

    def annotate_edge_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if not self._enabled:
                return payload
            payload["conversation_session_id"] = self._session_id
            payload["conversation_turn_index"] = self._turn_index
            event_type = payload.get("type")
        if event_type == "voice_listen_timeout":
            self._schedule_retry("listen_timeout_retry")
        elif (
            event_type == "turn_skipped"
            and payload.get("reason") == "empty_transcript"
        ):
            self._emit(
                "conversation_empty_transcript",
                source="server_turn_skipped",
            )
            self._schedule_retry("empty_transcript_retry")
        if event_type == "voice_utterance_captured":
            # 발화가 서버로 커밋된 순간부터 응답 감시를 건다. UI 는 이
            # 이벤트에서 "서버 처리 중"을 띄우므로, 감시가 여기서 시작해야
            # 그 표시가 무한히 남는 일이 없다.
            self._arm_reply_watchdog(stage=1)
        elif event_type in _REPLY_WATCHDOG_STAGE2_TYPES:
            # 서버가 응답을 시작했다. 이제 오디오가 실제로 오는지를 감시한다.
            self._arm_reply_watchdog(stage=2)
        elif event_type in _REPLY_WATCHDOG_DISARM_TYPES:
            self._disarm_reply_watchdog()
        return payload

    def expect_reply_delivery(
        self,
        *,
        event_id: int,
        session_id: str | None,
        turn_index: int | None,
        retry: Callable[[], bool],
    ) -> bool:
        with self._lock:
            if (
                not self._enabled
                or session_id != self._session_id
                or turn_index != self._turn_index
            ):
                return False
            previous = self._delivery_timer
            self._delivery_event_id = int(event_id)
            self._delivery_retry = retry
            timer = threading.Timer(
                self.delivery_ack_timeout_sec,
                self._delivery_timeout,
                kwargs={"event_id": int(event_id), "attempt": 1},
            )
            timer.daemon = True
            self._delivery_timer = timer
        if previous:
            previous.cancel()
        timer.start()
        return True

    def reply_ended(self, *, event_id: int, interrupted: bool) -> bool:
        if interrupted:
            return False
        with self._lock:
            if not self._enabled:
                return False
            if self._pending_reply_event_id != event_id:
                return False
            if self._last_reply_event_id == event_id:
                return False
            self._pending_reply_event_id = None
            self._last_reply_event_id = event_id
            self._turn_index += 1
        controlled = self._request_listen()
        self._emit(
            "conversation_listen_started",
            source="reply_audio_ended",
            voice_process_controlled=controlled,
        )
        return controlled

    def note_turn_completed(self, latency_record: dict[str, Any]) -> bool:
        conversation = latency_record.get("conversation")
        if not isinstance(conversation, dict) or not conversation.get("session_id"):
            return False
        with self._lock:
            accepted_for_continuation = (
                self._enabled
                and conversation["session_id"] == self._session_id
                and conversation.get("turn_index") == self._turn_index
                and isinstance(latency_record.get("phone_event_id"), int)
            )
            if accepted_for_continuation:
                self._pending_reply_event_id = int(
                    latency_record["phone_event_id"]
                )
                delivery_timer = self._delivery_timer
                self._delivery_timer = None
                self._delivery_event_id = None
                self._delivery_retry = None
            else:
                delivery_timer = None
        if delivery_timer:
            delivery_timer.cancel()
        record = {
            "type": "conversation_turn_completed",
            "captured_at_epoch": time.time(),
            "session_id": conversation["session_id"],
            "turn_index": conversation.get("turn_index"),
            "trace_id": latency_record.get("trace_id"),
            "latency": latency_record,
            "accepted_for_continuation": accepted_for_continuation,
        }
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as log_file:
                log_file.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            record["log_error"] = str(exc)
        if accepted_for_continuation:
            with self._lock:
                self._last_completed = deepcopy(record)
        return accepted_for_continuation

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "session_id": self._session_id,
                "turn_index": self._turn_index,
                "started_at": self._started_at,
                "log_path": str(self.log_path),
                "last_completed": deepcopy(self._last_completed),
                "pending_reply_event_id": self._pending_reply_event_id,
                "delivery_event_id": self._delivery_event_id,
                "delivery_watchdog_pending": self._delivery_timer is not None,
                "reply_watchdog_pending": self._reply_timer is not None,
                "reply_watchdog_stage": self._reply_stage,
                "reply_timeout_sec": self.reply_timeout_sec,
                "reply_audio_timeout_sec": self.reply_audio_timeout_sec,
                "drowsiness_context_mode": (
                    "test_override"
                    if self._drowsiness_context_override is not None
                    else "live"
                ),
                "drowsiness_context": deepcopy(
                    self._drowsiness_context_override
                ),
                "last_sent_drowsiness_context": deepcopy(
                    self._last_sent_drowsiness_context
                ),
            }

    def _schedule_retry(self, source: str) -> None:
        with self._lock:
            if self._retry_timer:
                self._retry_timer.cancel()
            timer = threading.Timer(
                0.15,
                self._run_retry,
                kwargs={"source": source},
            )
            timer.daemon = True
            self._retry_timer = timer
            timer.start()

    def _run_retry(self, *, source: str) -> None:
        with self._lock:
            if not self._enabled:
                return
            self._retry_timer = None
        controlled = self._request_listen()
        self._emit(
            "conversation_listen_started",
            source=source,
            voice_process_controlled=controlled,
        )

    def _arm_reply_watchdog(self, *, stage: int = 1) -> None:
        timeout = (
            self.reply_timeout_sec if stage == 1 else self.reply_audio_timeout_sec
        )
        if timeout <= 0:
            return
        with self._lock:
            if not self._enabled:
                return
            previous = self._reply_timer
            turn_index = self._turn_index
            self._reply_wait_turn = turn_index
            self._reply_stage = stage
            timer = threading.Timer(
                timeout,
                self._reply_timeout,
                kwargs={"turn_index": turn_index, "stage": stage},
            )
            timer.daemon = True
            self._reply_timer = timer
        if previous:
            previous.cancel()
        timer.start()

    def _disarm_reply_watchdog(self) -> None:
        with self._lock:
            timer = self._reply_timer
            self._reply_timer = None
            self._reply_wait_turn = None
            self._reply_stage = 0
        if timer:
            timer.cancel()

    def _reply_timeout(self, *, turn_index: int, stage: int = 1) -> None:
        with self._lock:
            if (
                not self._enabled
                or self._reply_wait_turn != turn_index
                or self._reply_stage != stage
            ):
                return
            self._reply_timer = None
            self._reply_wait_turn = None
            self._reply_stage = 0
        # 타임아웃은 "포기"가 아니라 안내다. 서버 generation 은 취소하지
        # 않으므로 늦게 도착한 응답은 그대로 재생된다. 여기서는 사용자에게
        # 알리고 청취를 다시 열어 대화가 굳지 않게만 한다.
        self._emit(
            "conversation_reply_timeout",
            waited_sec=(
                self.reply_timeout_sec if stage == 1 else self.reply_audio_timeout_sec
            ),
            stage=stage,
            source=(
                "no_reply_start_from_server"
                if stage == 1
                else "reply_started_but_audio_never_arrived"
            ),
        )
        self._schedule_retry("reply_timeout_retry")

    def _delivery_timeout(self, *, event_id: int, attempt: int) -> None:
        with self._lock:
            if (
                not self._enabled
                or self._delivery_event_id != event_id
            ):
                return
            retry = self._delivery_retry
            self._delivery_timer = None
        if attempt == 1 and retry is not None:
            delivered = bool(retry())
            self._emit(
                "phone_audio_delivery_retried",
                audio_event_id=event_id,
                delivered=delivered,
                attempt=2,
            )
            with self._lock:
                if (
                    not self._enabled
                    or self._delivery_event_id != event_id
                ):
                    return
                timer = threading.Timer(
                    self.delivery_ack_timeout_sec,
                    self._delivery_timeout,
                    kwargs={"event_id": event_id, "attempt": 2},
                )
                timer.daemon = True
                self._delivery_timer = timer
            timer.start()
            return
        with self._lock:
            if self._delivery_event_id != event_id:
                return
            self._delivery_event_id = None
            self._delivery_retry = None
        self._emit(
            "phone_audio_delivery_failed",
            audio_event_id=event_id,
            attempts=2,
        )
        self._schedule_retry("audio_delivery_failed_retry")

    def _request_listen(self) -> bool:
        with self._lock:
            override = deepcopy(self._drowsiness_context_override)
            turn_index = self._turn_index
        context = override
        if context is None and self.drowsiness_context_provider is not None:
            try:
                context = self.drowsiness_context_provider()
            except Exception as exc:
                self._emit(
                    "conversation_drowsiness_context_failed",
                    error=f"{type(exc).__name__}: {exc}",
                )
                context = None
        context = deepcopy(context) if isinstance(context, dict) else None
        controlled = self.edge_voice.request_listen(
            drowsiness_context=context,
        )
        if controlled:
            with self._lock:
                self._last_sent_drowsiness_context = deepcopy(context)
            self._emit(
                "conversation_drowsiness_context_sent",
                conversation_turn_index=turn_index,
                mode=(
                    "test_override"
                    if override is not None
                    else "live"
                ),
                drowsiness_context=deepcopy(context),
            )
        return controlled

    def _emit(self, event_type: str, **fields: Any) -> None:
        with self._lock:
            session_id = self._session_id
            turn_index = self._turn_index
        self.event_sink(
            {
                "type": event_type,
                "conversation_session_id": session_id,
                "conversation_turn_index": turn_index,
                "timestamp": time.time(),
                **fields,
            }
        )
