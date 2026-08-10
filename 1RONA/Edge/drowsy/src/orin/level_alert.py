from __future__ import annotations

"""Coordinate a level warning, phone playback, and a follow-up voice turn."""

import os
import threading
import time
import uuid
import wave
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from .edge_voice_service import EdgeVoiceProcess
from .phone_audio import PhoneAudioHub
from .rest_area import rest_area_speakable


def _rest_area_usable(context: dict[str, Any]) -> bool:
    """Only announce a rest area the recommendation API vouched for.

    Shares `rest_area.py` with the navigation payload so the spoken name and
    the map destination can never disagree.
    """
    return rest_area_speakable(context.get("rest_area"))


class LevelAlertCoordinator:
    """Keep each level action ordered across separate processes.

    The drowsiness model still owns the level. This class only guarantees the
    action order after the supervisor receives an accepted warning level:

        warning queued -> final warning second opens forced LISTEN
        -> warning playback ended -> continue forced LISTEN
    """

    def __init__(
        self,
        *,
        phone_audio: PhoneAudioHub,
        edge_voice: EdgeVoiceProcess,
        event_sink: Callable[[dict[str, Any]], dict[str, Any]],
        state_provider: Callable[[], str],
        wav_path: str | Path | None = None,
        wav_paths: dict[int, str | Path] | None = None,
        intervention_context_provider: (
            Callable[[], dict[str, Any] | None] | None
        ) = None,
        rest_stop_alert_index: int = 3,
    ):
        self.phone_audio = phone_audio
        self.edge_voice = edge_voice
        self.event_sink = event_sink
        # Which intervention names the recommended rest area instead of using
        # the generic escalation sentence. Matches the phone app's map intent.
        self.rest_stop_alert_index = max(1, int(rest_stop_alert_index))
        # 시연 모드 - 기본 False. False 인 동안 기존 동작과 완전히 동일하다.
        self.demo_suppress_interventions = False
        self._demo_suppressed_action: dict[str, Any] | None = None
        self.state_provider = state_provider
        self.intervention_context_provider = intervention_context_provider
        level1_path = Path(
            wav_path
            or os.environ.get(
                "ILONA_LEVEL1_WAV",
                "/home/orin/ilona-drowsy/assets/warnings/level1.wav",
            )
        ).expanduser()
        configured_paths = {
            1: level1_path,
            2: Path(
                os.environ.get(
                    "ILONA_LEVEL2_WAV",
                    "/home/orin/ilona-drowsy/assets/warnings/level2.wav",
                )
            ).expanduser(),
            3: Path(
                os.environ.get(
                    "ILONA_LEVEL3_WAV",
                    "/home/orin/ilona-drowsy/assets/warnings/level3.wav",
                )
            ).expanduser(),
        }
        if wav_paths:
            configured_paths.update(
                {
                    int(level): Path(path).expanduser()
                    for level, path in wav_paths.items()
                }
            )
        self.wav_paths = configured_paths
        # Compatibility for status consumers and tests written before
        # per-level warning files were introduced.
        self.wav_path = self.wav_paths[1]
        self.cooldown_sec = float(
            os.environ.get("ILONA_LEVEL1_ALERT_COOLDOWN_SEC", "15")
        )
        self.fallback_margin_sec = float(
            os.environ.get("ILONA_LEVEL1_AUDIO_END_MARGIN_SEC", "1")
        )
        # Do not wait for the phone's ``audio_ended`` acknowledgement to open
        # the microphone.  Drivers naturally begin answering during the last
        # words of a warning, and opening LISTEN slightly early preserves that
        # first syllable.  This only affects input capture; the warning WAV is
        # still non-preemptive and plays to completion.
        self.early_listen_sec = max(
            0.0,
            float(os.environ.get("ILONA_WARNING_EARLY_LISTEN_SEC", "1.0")),
        )
        self.retry_interval_sec = float(
            os.environ.get("ILONA_WARNING_RETRY_INTERVAL_SEC", "1")
        )
        self.retry_max_sec = float(
            os.environ.get("ILONA_WARNING_RETRY_MAX_SEC", "30")
        )
        self.dynamic_timeout_sec = max(
            1.0,
            float(
                os.environ.get(
                    "ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC", "8"
                )
            ),
        )
        # Once a level action has started, keep its warning -> listen turn
        # atomic by default. The detector level can legitimately chatter while
        # the warning is playing; cancelling here used to leave the user with a
        # warning but no microphone follow-up.
        self.cancel_on_state_change = (
            os.environ.get("ILONA_LEVEL1_CANCEL_ON_STATE_CHANGE", "0").lower()
            in {"1", "true", "yes", "on"}
        )
        self._lock = threading.RLock()
        self._unsubscribe: Callable[[], None] | None = None
        self._timer: threading.Timer | None = None
        self._early_listen_timer: threading.Timer | None = None
        self._early_listen_event_id: int | None = None
        self._retry_timer: threading.Timer | None = None
        self._retry_payload: dict[str, Any] | None = None
        self._retry_deadline_monotonic: float | None = None
        self._generation = 0
        self._pending_event_id: int | None = None
        self._pending_level: int | None = None
        self._pending_allow_any_state = False
        self._pending_cancelled_reason: str | None = None
        self._active_listen_event_id: int | None = None
        self._preempt_target: int | None = None
        self._last_trigger_monotonic: float | None = None
        self._last_trigger_level: int | None = None
        self._last_action_generation_id: int | None = None
        self._pending_action_context: dict[str, Any] = {}
        self._last_result: dict[str, Any] | None = None
        self._dynamic_request: dict[str, Any] | None = None
        self._dynamic_timer: threading.Timer | None = None

    def start(
        self,
        subscribe: Callable[
            [Callable[[dict[str, Any]], None]], Callable[[], None]
        ],
    ) -> None:
        with self._lock:
            if self._unsubscribe is None:
                self._unsubscribe = subscribe(self.handle_event)

    def stop(self) -> None:
        with self._lock:
            unsubscribe = self._unsubscribe
            self._unsubscribe = None
        if unsubscribe:
            unsubscribe()
        self.cancel("runtime_shutdown", immediate=True)

    def set_demo_suppression(self, enabled: bool) -> dict[str, Any]:
        """시연 모드 - 실감지가 만드는 개입 발화를 조용히 동결한다.

        기본 서비스 동작에는 손대지 않는다: 이 플래그의 기본값은 False 이고,
        False 인 동안 handle_event 는 기존과 바이트 단위로 동일하게 동작한다.

        켜져 있는 동안 첫 warning_action_requested 는 억제되고 pending 으로
        남는다 - pending 이 관찰 창을 막아 2차 이후 요청·휴게소 안내·긴급통화가
        전부 자연히 멈춘다(시연 중 통제 밖 지도/통화가 뜨면 안 되므로 의도된
        동결이다). 끌 때 demo_release_suppressed() 로 pending 을 해제해
        평소 사다리로 복귀시킨다.
        """
        with self._lock:
            self.demo_suppress_interventions = bool(enabled)
        if enabled:
            # 이미 예약된 재시도가 게이트를 우회해 발화하는 것을 막는다.
            self._cancel_retry()
        return {"demo_suppress_interventions": bool(enabled)}

    def demo_release_suppressed(self) -> dict[str, Any] | None:
        """억제로 pending 에 남은 개입을 돌려주고 비운다. 시연 종료 시 호출."""
        with self._lock:
            suppressed = self._demo_suppressed_action
            self._demo_suppressed_action = None
        return suppressed

    def handle_event(self, event: dict[str, Any]) -> None:
        event_type = event.get("type")
        if event_type == "warning_action_requested":
            if self.demo_suppress_interventions:
                # 시연 큐 콘솔이 발화를 대신한다. 실판정 발화만 막고 감지
                # 파이프라인·상태 표시는 그대로 둔다. pending 해제는 시연
                # 종료(demo_release_suppressed)에서 한다.
                with self._lock:
                    self._demo_suppressed_action = {
                        "level": int(event.get("level", 0)),
                        "intervention_index": int(
                            event.get("intervention_index") or 1
                        ),
                        "generation_id": int(event.get("generation_id", 0)),
                    }
                self.event_sink(
                    {
                        "type": "warning_action_suppressed",
                        "reason": "demo_mode",
                        **self._demo_suppressed_action,
                    }
                )
                return
            level = int(event.get("level", 0))
            with self._lock:
                force = self._preempt_target == level
                if force:
                    self._preempt_target = None
            intervention_index = int(event.get("intervention_index") or 1)
            severe = bool(event.get("severe", False))
            trigger_kwargs = {
                "source": "intervention_control",
                "force": force,
                "level": level,
                "action_generation_id": int(event.get("generation_id", 0)),
                "management_session_id": event.get(
                    "management_session_id"
                ),
                "required_action": event.get("required_action"),
                "intervention_index": intervention_index,
                "severe": severe,
            }
            if intervention_index >= 2 and not severe:
                result = self.trigger_dynamic(
                    prefer_rest_stop_alert=(
                        intervention_index == self.rest_stop_alert_index
                    ),
                    **trigger_kwargs,
                )
            else:
                result = self.trigger(**trigger_kwargs)
            if not result.get("ok"):
                self.event_sink(
                    {
                        "type": "warning_action_rejected",
                        "level": level,
                        "generation_id": event.get("generation_id"),
                        **result,
                        "timestamp": time.time(),
                    }
                )
                if result.get("reason") in {
                    "phone_audio_unavailable",
                    "warning_cooldown",
                }:
                    delay = (
                        float(result.get("remaining_sec", 0.0)) + 0.05
                        if result.get("reason") == "warning_cooldown"
                        else self.retry_interval_sec
                    )
                    self._schedule_retry(
                        level=level,
                        action_generation_id=int(
                            event.get("generation_id", 0)
                        ),
                        delay_sec=delay,
                        reason=str(result.get("reason")),
                        action_context={
                            "management_session_id": event.get(
                                "management_session_id"
                            ),
                            "required_action": event.get("required_action"),
                            "intervention_index": event.get(
                                "intervention_index"
                            ),
                            "severe": bool(event.get("severe", False)),
                        },
                    )
            return
        if (
            event_type in {
                "voice_remote_turn_failed",
                "voice_intervention_request_failed",
            }
            and event.get("request_kind")
            in {"intervention", "rest_stop_alert"}
        ):
            self._fallback_dynamic(
                str(event.get("reason") or event_type),
                request_id=event.get("request_id")
                or event.get("utterance_id"),
            )
            return
        if event_type == "higher_level_preempted":
            with self._lock:
                self._preempt_target = int(event.get("to_level", 0))
            self.cancel(
                f"preempted_by_level_{event.get('to_level')}",
                immediate=True,
            )
            return
        if (
            event_type == "state_transition"
            and event.get("from") == "LEVEL_1"
            and event.get("to") != "LEVEL_1"
            and self.cancel_on_state_change
        ):
            self.cancel(f"state_changed_to_{event.get('to')}")
            return
        if event_type in {
            "voice_listen_timeout",
            "voice_utterance_captured",
            "wake_voice_resumed",
        }:
            with self._lock:
                self._active_listen_event_id = None

    def trigger_dynamic(
        self,
        *,
        source: str,
        force: bool = False,
        allow_any_state: bool = False,
        level: int = 2,
        action_generation_id: int | None = None,
        management_session_id: int | None = None,
        required_action: str | None = None,
        intervention_index: int | None = None,
        severe: bool = False,
        prefer_rest_stop_alert: bool = False,
    ) -> dict[str, Any]:
        """Request a context-aware server warning; cached WAV is fallback."""
        request_id = uuid.uuid4().hex
        context: dict[str, Any] = {}
        if self.intervention_context_provider is not None:
            try:
                provided = self.intervention_context_provider()
                if isinstance(provided, dict):
                    context.update(deepcopy(provided))
            except Exception as exc:
                self.event_sink(
                    {
                        "type": "dynamic_intervention_context_failed",
                        "request_id": request_id,
                        "error": f"{type(exc).__name__}: {exc}",
                        "timestamp": time.time(),
                    }
                )
        action_context = {
            "request_kind": (
                "rest_stop_alert"
                if prefer_rest_stop_alert and _rest_area_usable(context)
                else "intervention"
            ),
            "request_id": request_id,
            "event": "DROWSINESS_RECONFIRMED",
            "management_active": True,
            "management_session_id": management_session_id,
            "action_generation_id": action_generation_id,
            "intervention_index": int(intervention_index or 2),
            "pending_intervention_count_after_delivery": int(
                intervention_index or 2
            ),
            "required_action": required_action,
            "fallback_speech_text": {
                "INITIAL_ALERT": (
                    "졸음 신호가 감지됐어요. 전방에 집중해 주세요."
                ),
                "DIRECT_REMINDER": (
                    "졸음 신호가 다시 감지됐어요. 자세를 바로잡아 주세요."
                ),
                "STRONG_REST_RECOMMENDATION": (
                    "졸음이 계속되고 있어요. 안전한 곳에서 잠시 쉬어 주세요."
                ),
                "REST_STOP_GUIDANCE": (
                    "계속 운전하기 위험해 보여요. 가까운 쉼터를 안내할게요."
                ),
            }.get(str(required_action)),
            "audio_level": int(level),
            "fallback_audio_level": int(level),
            "severe": bool(severe),
        }
        context.update(action_context)
        pending = {
            **action_context,
            "source": source,
            "force": bool(force),
            "allow_any_state": bool(allow_any_state),
            "requested_at": time.time(),
            "phone_event_id": None,
            "playback_confirmed": False,
        }
        timer = threading.Timer(
            self.dynamic_timeout_sec,
            self._dynamic_timeout,
            kwargs={"request_id": request_id},
        )
        timer.daemon = True
        with self._lock:
            old_timer = self._dynamic_timer
            self._dynamic_timer = timer
            self._dynamic_request = pending
        if old_timer:
            old_timer.cancel()
        request_method = getattr(
            self.edge_voice, "request_intervention", None
        )
        result = (
            request_method(
                drowsiness_context=context,
                request_kind=action_context["request_kind"],
            )
            if callable(request_method)
            else {
                "ok": False,
                "request_id": request_id,
                "reason": "edge_intervention_not_supported",
            }
        )
        self.event_sink(
            {
                "type": (
                    "dynamic_intervention_requested"
                    if result.get("ok")
                    else "dynamic_intervention_request_failed"
                ),
                **action_context,
                "timeout_sec": self.dynamic_timeout_sec,
                "reason": result.get("reason"),
                "timestamp": time.time(),
            }
        )
        if result.get("ok"):
            timer.start()
            return {
                "ok": True,
                "delivery": "dynamic_server",
                **action_context,
            }
        fallback = self._fallback_dynamic(
            str(result.get("reason") or "dynamic_request_failed"),
            request_id=request_id,
        )
        return {
            **fallback,
            "delivery": "cached_wav_fallback",
            "dynamic_failure": result.get("reason"),
        }

    def accept_dynamic_reply(
        self,
        *,
        request_id: str,
        phone_event_id: int,
    ) -> dict[str, Any] | None:
        """Bind a server PCM response to the pending management action."""
        with self._lock:
            pending = self._dynamic_request
            if (
                pending is None
                or str(pending["request_id"]) != str(request_id)
            ):
                return None
            pending["phone_event_id"] = int(phone_event_id)
            context = deepcopy(pending)
        self.event_sink(
            {
                "type": "dynamic_intervention_reply_queued",
                "warning_event_id": int(phone_event_id),
                **self._public_dynamic_context(context),
                "timestamp": time.time(),
            }
        )
        return context

    def dynamic_playback_started(
        self, phone_event_id: int
    ) -> dict[str, Any] | None:
        with self._lock:
            pending = self._dynamic_request
            if (
                pending is None
                or int(pending.get("phone_event_id") or -1)
                != int(phone_event_id)
            ):
                return None
            timer = self._dynamic_timer
            self._dynamic_timer = None
            pending["playback_confirmed"] = True
            context = deepcopy(pending)
        if timer:
            timer.cancel()
        self.event_sink(
            {
                "type": "warning_playback_started",
                "level": int(context["audio_level"]),
                "warning_event_id": int(phone_event_id),
                "action_generation_id": context.get(
                    "action_generation_id"
                ),
                "management_session_id": context.get(
                    "management_session_id"
                ),
                "required_action": context.get("required_action"),
                "intervention_index": context.get("intervention_index"),
                "delivery": "dynamic_server",
                "request_id": context.get("request_id"),
                "timestamp": time.time(),
            }
        )
        self.event_sink(
            {
                "type": "dynamic_intervention_playback_confirmed",
                "warning_event_id": int(phone_event_id),
                **self._public_dynamic_context(context),
                "timestamp": time.time(),
            }
        )
        return context

    def dynamic_audio_ended(
        self,
        phone_event_id: int,
        *,
        interrupted: bool = False,
        source: str = "phone_dynamic_audio_ended",
    ) -> bool:
        """서버 생성 문장의 재생이 끝났음을 보고받는다.

        출력이 인형 스피커로 갈 수도 있으므로 호출자가 출처를 밝힌다. 로그에서
        어느 장치가 개입을 확정했는지 구분되어야 한다 - 앱 팀이 이 로그로
        rest_stop_guidance_started의 발행 시점을 판단한다.
        """
        with self._lock:
            pending = self._dynamic_request
            if (
                pending is None
                or int(pending.get("phone_event_id") or -1)
                != int(phone_event_id)
            ):
                return False
            if interrupted and not bool(
                pending.get("playback_confirmed", False)
            ):
                request_id = str(pending["request_id"])
            else:
                request_id = None
        if request_id is not None:
            return bool(
                self._fallback_dynamic(
                    "dynamic_audio_failed_before_playback",
                    request_id=request_id,
                ).get("ok")
            )
        with self._lock:
            pending = self._dynamic_request
            if (
                pending is None
                or int(pending.get("phone_event_id") or -1)
                != int(phone_event_id)
            ):
                return False
            self._dynamic_request = None
            timer = self._dynamic_timer
            self._dynamic_timer = None
            context = deepcopy(pending)
        if timer:
            timer.cancel()
        if interrupted:
            self.event_sink(
                {
                    "type": "dynamic_intervention_playback_interrupted",
                    "warning_event_id": int(phone_event_id),
                    **self._public_dynamic_context(context),
                    "timestamp": time.time(),
                }
            )
            self.event_sink(
                {
                    "type": "warning_playback_finished",
                    "level": int(context["audio_level"]),
                    "warning_event_id": int(phone_event_id),
                    "completion_source": (
                        "phone_dynamic_audio_interrupted"
                    ),
                    "management_session_id": context.get(
                        "management_session_id"
                    ),
                    "required_action": context.get("required_action"),
                    "intervention_index": context.get(
                        "intervention_index"
                    ),
                    "delivery": "dynamic_server",
                    "request_id": context.get("request_id"),
                    "timestamp": time.time(),
                }
            )
            return True
        self.event_sink(
            {
                "type": "warning_playback_finished",
                "level": int(context["audio_level"]),
                "warning_event_id": int(phone_event_id),
                "completion_source": source,
                "management_session_id": context.get(
                    "management_session_id"
                ),
                "required_action": context.get("required_action"),
                "intervention_index": context.get("intervention_index"),
                "delivery": "dynamic_server",
                "request_id": context.get("request_id"),
                "timestamp": time.time(),
            }
        )
        controlled = self.edge_voice.request_listen(
            drowsiness_context=self._listen_context()
        )
        self.event_sink(
            {
                "type": (
                    "level_followup_listen_started"
                    if controlled
                    else "level_followup_listen_cancelled"
                ),
                "level": int(context["audio_level"]),
                "warning_event_id": int(phone_event_id),
                "delivery": "dynamic_server",
                "voice_process_controlled": controlled,
                "reason": None if controlled else "voice_control_failed",
                "timestamp": time.time(),
            }
        )
        return True

    @staticmethod
    def _public_dynamic_context(context: dict[str, Any]) -> dict[str, Any]:
        return {
            key: context.get(key)
            for key in (
                "request_id",
                "management_session_id",
                "action_generation_id",
                "intervention_index",
                "pending_intervention_count_after_delivery",
                "required_action",
                "audio_level",
            )
        }

    def _dynamic_timeout(self, *, request_id: str) -> None:
        self._fallback_dynamic(
            "dynamic_playback_start_timeout",
            request_id=request_id,
        )

    def _fallback_dynamic(
        self, reason: str, *, request_id: str | None
    ) -> dict[str, Any]:
        with self._lock:
            pending = self._dynamic_request
            if pending is None:
                return {"ok": False, "reason": "no_dynamic_request"}
            if request_id and str(pending["request_id"]) != str(request_id):
                return {"ok": False, "reason": "stale_dynamic_request"}
            self._dynamic_request = None
            timer = self._dynamic_timer
            self._dynamic_timer = None
            context = deepcopy(pending)
        if timer and timer is not threading.current_thread():
            timer.cancel()
        self.edge_voice.resume_wake(
            drowsiness_context=self._listen_context()
        )
        self.event_sink(
            {
                "type": "dynamic_intervention_fallback_started",
                **self._public_dynamic_context(context),
                "reason": reason,
                "timestamp": time.time(),
            }
        )
        return self.trigger(
            source=f"dynamic_fallback:{reason}",
            force=True,
            allow_any_state=bool(context.get("allow_any_state")),
            level=int(context.get("fallback_audio_level") or 2),
            action_generation_id=context.get("action_generation_id"),
            management_session_id=context.get("management_session_id"),
            required_action=context.get("required_action"),
            intervention_index=context.get("intervention_index"),
            severe=bool(context.get("severe", False)),
        )

    def trigger(
        self,
        *,
        source: str,
        force: bool = False,
        allow_any_state: bool = False,
        level: int = 1,
        action_generation_id: int | None = None,
        management_session_id: int | None = None,
        required_action: str | None = None,
        intervention_index: int | None = None,
        severe: bool = False,
    ) -> dict[str, Any]:
        connected_clients = int(
            self.phone_audio.status().get("connected_clients", 0)
        )
        if connected_clients <= 0:
            return {
                "ok": False,
                "reason": "phone_audio_unavailable",
                "connected_clients": connected_clients,
            }
        wav_path = self.wav_paths.get(level, self.wav_paths[1])
        try:
            wav_bytes, duration_sec = self._load_wav(wav_path)
        except (OSError, EOFError, wave.Error) as exc:
            result = {
                "ok": False,
                "reason": "warning_wav_unavailable",
                "level": level,
                "wav_path": str(wav_path),
                "error": str(exc),
            }
            with self._lock:
                self._last_result = deepcopy(result)
            self.event_sink(
                {
                    "type": "level1_warning_failed",
                    **result,
                    "timestamp": time.time(),
                }
            )
            return result

        now = time.monotonic()
        with self._lock:
            # A cooldown suppresses repeated warnings at the same/lower
            # severity. It must never delay an upward transition, even when
            # the previous WAV has already ended and there is no active action
            # left for InterventionControl to preempt.
            upward_transition = (
                self._last_trigger_level is not None
                and level > self._last_trigger_level
            )
            distinct_management_action = (
                action_generation_id is not None
                and action_generation_id != self._last_action_generation_id
            )
            effective_force = (
                force or upward_transition or distinct_management_action
            )
            if self._pending_event_id is not None and not effective_force:
                return {
                    "ok": False,
                    "reason": "warning_already_pending",
                    "event_id": self._pending_event_id,
                }
            if (
                not effective_force
                and self._last_trigger_monotonic is not None
                and now - self._last_trigger_monotonic < self.cooldown_sec
            ):
                return {
                    "ok": False,
                    "reason": "warning_cooldown",
                    "remaining_sec": round(
                        self.cooldown_sec - (now - self._last_trigger_monotonic), 3
                    ),
                }
            old_timer = self._timer
            self._timer = None
            old_early_listen_timer = self._early_listen_timer
            self._early_listen_timer = None
            self._early_listen_event_id = None
            self._generation += 1
            generation = self._generation
            self._pending_event_id = -1
            self._pending_level = level
            self._pending_allow_any_state = allow_any_state
            self._pending_cancelled_reason = None
            self._pending_action_context = {
                "management_session_id": management_session_id,
                "required_action": required_action,
                "intervention_index": intervention_index,
                "severe": bool(severe),
            }
            self._active_listen_event_id = None
            self._last_trigger_monotonic = now
            self._last_trigger_level = level
            self._last_action_generation_id = action_generation_id
            retry_timer = self._retry_timer
            self._retry_timer = None
            self._retry_payload = None
            self._retry_deadline_monotonic = None
        if old_timer:
            old_timer.cancel()
        if old_early_listen_timer:
            old_early_listen_timer.cancel()
        if retry_timer and retry_timer is not threading.current_thread():
            retry_timer.cancel()

        microphone_paused = self.edge_voice.pause_listening()
        event = self.event_sink(
            {
                "type": "level1_warning_queued",
                "level": level,
                "action_generation_id": action_generation_id,
                "management_session_id": management_session_id,
                "required_action": required_action,
                "intervention_index": intervention_index,
                "severe": bool(severe),
                "source": source,
                "wav_path": str(wav_path),
                "duration_sec": round(duration_sec, 3),
                "microphone_paused": microphone_paused,
                "timestamp": time.time(),
            }
        )
        event_id = int(event["event_id"])
        with self._lock:
            if generation != self._generation:
                return {"ok": False, "reason": "warning_superseded"}
            self._pending_event_id = event_id

        metadata = self.phone_audio.publish(
            wav_bytes,
            event_id=event_id,
            kind=f"level{level}_warning",
            priority=100 + level,
            interrupt=True,
        )
        self.event_sink(
            {
                "type": "warning_playback_started",
                "level": level,
                "warning_event_id": event_id,
                "reply_id": metadata["reply_id"],
                "action_generation_id": action_generation_id,
                "management_session_id": management_session_id,
                "required_action": required_action,
                "intervention_index": intervention_index,
                "severe": bool(severe),
                "connected_clients": self.phone_audio.status()[
                    "connected_clients"
                ],
                "delivered_clients": metadata.get("delivered_clients", 0),
                "timestamp": time.time(),
            }
        )
        timer = threading.Timer(
            duration_sec + self.fallback_margin_sec,
            self._finish_warning,
            kwargs={
                "event_id": event_id,
                "source": "duration_fallback",
                "generation": generation,
            },
        )
        timer.daemon = True
        early_listen_timer: threading.Timer | None = None
        if self.early_listen_sec > 0.0:
            early_listen_timer = threading.Timer(
                max(0.0, duration_sec - self.early_listen_sec),
                self._start_early_listen,
                kwargs={
                    "event_id": event_id,
                    "generation": generation,
                    "level": level,
                },
            )
            early_listen_timer.daemon = True
        with self._lock:
            if generation == self._generation:
                self._timer = timer
                timer.start()
                if early_listen_timer is not None:
                    self._early_listen_timer = early_listen_timer
                    early_listen_timer.start()
            result = {
                "ok": True,
                "event_id": event_id,
                "reply_id": metadata["reply_id"],
                "wav_path": str(wav_path),
                "duration_sec": round(duration_sec, 3),
                "priority": metadata["priority"],
                "interrupt": metadata["interrupt"],
                "microphone_paused": microphone_paused,
            }
            self._last_result = deepcopy(result)
        return result

    def _listen_context(self) -> dict[str, Any] | None:
        """LISTEN을 열 때 같이 보낼 졸음 맥락.

        이걸 빼고 request_listen()을 호출하면 그 턴의 발화가 맥락 없이 서버로
        나간다. 서버는 management_active/recovery_state를 못 받아 졸음 단계만으로
        판정하고, 회복 후에도 경고 톤을 유지한다(서버 점검 2026-08-06).
        """
        if self.intervention_context_provider is None:
            return None
        try:
            context = self.intervention_context_provider()
        except Exception:
            return None
        return context if isinstance(context, dict) else None

    def audio_ended(
        self, event_id: int, source: str = "phone_audio_ended"
    ) -> bool:
        """재생 종료를 보고받아 경고를 확정한다.

        출력이 인형 스피커로 갈 수도 있으므로 호출자가 출처를 밝힌다. 기본값은
        폰이다 - 로그에서 어느 장치가 사다리를 넘겼는지 구분되어야 한다.
        """
        return self._finish_warning(
            event_id=event_id,
            source=source,
            generation=None,
        )

    def _start_early_listen(
        self,
        *,
        event_id: int,
        generation: int,
        level: int,
    ) -> bool:
        """Open VAD shortly before a warning finishes without stopping audio."""
        # provider는 supervisor.snapshot()을 거쳐 _machine_lock을 잡는다.
        # supervisor는 _machine_lock을 잡은 채 이벤트 구독자(= 이 클래스)를
        # 호출하므로, self._lock을 쥐고 provider를 부르면 락 순서가 역전되어
        # 교착된다. 락 밖에서 미리 만들어 둔다.
        listen_context = self._listen_context()
        with self._lock:
            if (
                self._pending_event_id != event_id
                or generation != self._generation
                or self._pending_cancelled_reason is not None
            ):
                return False
            self._early_listen_timer = None
            allow_any_state = self._pending_allow_any_state

            # Keep the coordinator lock across the control signal. Otherwise
            # an almost-simultaneous ``audio_ended`` can open a second LISTEN
            # while this timer is still delivering its first signal, losing
            # the preroll captured in the warning tail.
            state = self.state_provider()
            allowed = (
                allow_any_state
                or not self.cancel_on_state_change
                or state == f"LEVEL_{level}"
            )
            controlled = (
                self.edge_voice.request_listen(
                    drowsiness_context=listen_context
                )
                if allowed
                else False
            )
            still_current = (
                self._pending_event_id == event_id
                and generation == self._generation
                and self._pending_cancelled_reason is None
            )
            if controlled and still_current:
                self._early_listen_event_id = event_id

        if not allowed:
            self.event_sink(
                {
                    "type": "warning_early_listen_skipped",
                    "level": level,
                    "warning_event_id": event_id,
                    "reason": "state_no_longer_allows_followup",
                    "state": state,
                    "timestamp": time.time(),
                }
            )
            return False
        if controlled and not still_current:
            # A higher-level warning or shutdown won the race while the
            # control signal was being delivered.  Do not leave a microphone
            # open for an obsolete warning.
            self.edge_voice.resume_wake(
                drowsiness_context=listen_context
            )
            controlled = False

        self.event_sink(
            {
                "type": (
                    "warning_early_listen_started"
                    if controlled
                    else "warning_early_listen_failed"
                ),
                "level": level,
                "warning_event_id": event_id,
                "lead_sec": round(self.early_listen_sec, 3),
                "voice_process_controlled": controlled,
                "timestamp": time.time(),
            }
        )
        return controlled

    def _finish_warning(
        self,
        *,
        event_id: int,
        source: str,
        generation: int | None,
    ) -> bool:
        # provider는 supervisor.snapshot()을 거쳐 _machine_lock을 잡는다.
        # supervisor는 _machine_lock을 잡은 채 이벤트 구독자(= 이 클래스)를
        # 호출하므로, self._lock을 쥐고 provider를 부르면 락 순서가 역전되어
        # 교착된다. 락 밖에서 미리 만들어 둔다.
        listen_context = self._listen_context()
        with self._lock:
            if self._pending_event_id != event_id:
                return False
            if generation is not None and generation != self._generation:
                return False
            allow_any_state = self._pending_allow_any_state
            cancelled_reason = self._pending_cancelled_reason
            action_context = deepcopy(self._pending_action_context)
            timer = self._timer
            self._timer = None
            early_listen_timer = self._early_listen_timer
            self._early_listen_timer = None
            early_listen_active = self._early_listen_event_id == event_id
            if early_listen_active:
                self._early_listen_event_id = None
            self._pending_event_id = None
            level = self._pending_level or 1
            self._pending_level = None
            self._pending_allow_any_state = False
            self._pending_cancelled_reason = None
            self._pending_action_context = {}
        if timer and source != "duration_fallback":
            timer.cancel()
        if early_listen_timer:
            early_listen_timer.cancel()

        state = self.state_provider()
        # A completed warning at every level gets the same forced LISTEN turn.
        # The VAD then gives the driver LISTEN_TIMEOUT_MS (currently 6 seconds)
        # to begin speaking; endpoint timing applies only after speech begins.
        listen_started = cancelled_reason is None and (
            allow_any_state
            or not self.cancel_on_state_change
            or state == f"LEVEL_{level}"
        )
        # A successfully opened early LISTEN must not be reset here.  Resetting
        # it would discard speech the driver began during the warning's final
        # second and would restart the six-second listen timeout.
        controlled = (
            True
            if listen_started and early_listen_active
            else (
                self.edge_voice.request_listen(
                    drowsiness_context=listen_context
                )
                if listen_started
                else self.edge_voice.resume_wake(
                    drowsiness_context=listen_context
                )
            )
        )
        listen_active = listen_started and controlled
        status_provider = getattr(self.edge_voice, "status", None)
        voice_status = (
            status_provider()
            if callable(status_provider)
            else {"running": bool(controlled)}
        )
        if listen_active:
            with self._lock:
                self._active_listen_event_id = event_id
        self.event_sink(
            {
                "type": "warning_playback_finished",
                "level": level,
                "warning_event_id": event_id,
                "completion_source": source,
                **action_context,
                "early_listen_active": early_listen_active,
                "timestamp": time.time(),
            }
        )
        self.event_sink(
            {
                # Keep the existing Level 1 event name for dashboard/log
                # compatibility; use a generic event for higher levels.
                "type": (
                    (
                        "level1_followup_listen_started"
                        if listen_active
                        else "level1_followup_listen_cancelled"
                    )
                    if level == 1
                    else (
                        "level_followup_listen_started"
                        if listen_active
                        else "level_followup_listen_cancelled"
                    )
                ),
                "level": level,
                "warning_event_id": event_id,
                "completion_source": source,
                "early_listen_active": early_listen_active,
                "cancelled_reason": cancelled_reason,
                "state": state,
                "voice_process_controlled": controlled,
                "reason": (
                    None
                    if listen_active
                    else (
                        cancelled_reason
                        or (
                            (
                                "voice_server_disconnected"
                                if voice_status.get("transport")
                                == "websocket_stream"
                                and not voice_status.get("server_connected")
                                else (
                                    "edge_voice_process_unavailable"
                                    if not voice_status.get("running")
                                    else "voice_control_failed"
                                )
                            )
                            if listen_started
                            else "state_no_longer_allows_followup"
                        )
                    )
                ),
                "timestamp": time.time(),
            }
        )
        return listen_active

    def cancel(self, reason: str, *, immediate: bool = False) -> bool:
        if reason == "new_session":
            with self._lock:
                self._last_trigger_monotonic = None
                self._last_trigger_level = None
                self._last_action_generation_id = None
        retry_cancelled = self._cancel_retry()
        with self._lock:
            dynamic_request = self._dynamic_request
            dynamic_timer = self._dynamic_timer
            if immediate or reason in {"new_session", "runtime_shutdown"}:
                self._dynamic_request = None
                self._dynamic_timer = None
        if dynamic_timer and (
            immediate or reason in {"new_session", "runtime_shutdown"}
        ):
            dynamic_timer.cancel()
        dynamic_cancelled = dynamic_request is not None and (
            immediate or reason in {"new_session", "runtime_shutdown"}
        )
        early_listen_timer: threading.Timer | None = None
        # provider는 supervisor.snapshot()을 거쳐 _machine_lock을 잡는다.
        # supervisor는 _machine_lock을 잡은 채 이벤트 구독자(= 이 클래스)를
        # 호출하므로, self._lock을 쥐고 provider를 부르면 락 순서가 역전되어
        # 교착된다. 락 밖에서 미리 만들어 둔다.
        listen_context = self._listen_context()
        with self._lock:
            event_id = self._pending_event_id
            if event_id is None:
                active_event_id = self._active_listen_event_id
                if active_event_id is None:
                    if dynamic_cancelled:
                        self.edge_voice.resume_wake(
                            drowsiness_context=listen_context
                        )
                    return retry_cancelled or dynamic_cancelled
                self._active_listen_event_id = None
            else:
                active_event_id = None
            if active_event_id is not None:
                timer = None
            else:
                self._pending_cancelled_reason = reason
                self._pending_allow_any_state = False
                timer = self._timer if immediate else None
                early_listen_timer = (
                    self._early_listen_timer if immediate else None
                )
                if immediate:
                    self._generation += 1
                    self._timer = None
                    self._early_listen_timer = None
                    self._early_listen_event_id = None
                    self._pending_event_id = None
                    self._pending_level = None
                    self._pending_cancelled_reason = None
                    self._pending_action_context = {}
        if timer:
            timer.cancel()
        if immediate and early_listen_timer:
            early_listen_timer.cancel()
        if active_event_id is not None:
            resumed = self.edge_voice.resume_wake(
                drowsiness_context=listen_context
            )
            self.event_sink(
                {
                    "type": "level1_followup_listen_cancelled",
                    "warning_event_id": active_event_id,
                    "reason": reason,
                    "voice_process_controlled": resumed,
                    "timestamp": time.time(),
                }
            )
            return True
        # During normal cancellation, keep the microphone paused until the
        # phone reports audio_ended (or the duration fallback fires).
        resumed = (
            self.edge_voice.resume_wake(
                drowsiness_context=self._listen_context()
            )
            if immediate
            else False
        )
        self.event_sink(
            {
                "type": "level1_warning_cancelled",
                "warning_event_id": event_id,
                "reason": reason,
                "voice_process_controlled": resumed,
                "resume_deferred_until_audio_end": not immediate,
                "timestamp": time.time(),
            }
        )
        return True

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "wav_path": str(self.wav_path),
                "wav_available": self.wav_path.is_file(),
                "wav_paths": {
                    str(level): {
                        "path": str(path),
                        "available": path.is_file(),
                    }
                    for level, path in sorted(self.wav_paths.items())
                },
                "cooldown_sec": self.cooldown_sec,
                "early_listen_sec": self.early_listen_sec,
                "cancel_on_state_change": self.cancel_on_state_change,
                "pending_event_id": self._pending_event_id,
                "pending_level": self._pending_level,
                "pending_cancelled_reason": self._pending_cancelled_reason,
                "pending_action_context": deepcopy(
                    self._pending_action_context
                ),
                "early_listen_event_id": self._early_listen_event_id,
                "active_listen_event_id": self._active_listen_event_id,
                "preempt_target": self._preempt_target,
                "last_trigger_level": self._last_trigger_level,
                "retry_pending": self._retry_payload is not None,
                "retry_payload": deepcopy(self._retry_payload),
                "retry_deadline_monotonic": self._retry_deadline_monotonic,
                "dynamic_timeout_sec": self.dynamic_timeout_sec,
                "dynamic_request": deepcopy(self._dynamic_request),
                "dynamic_timeout_pending": self._dynamic_timer is not None,
                "last_result": deepcopy(self._last_result),
            }

    def _schedule_retry(
        self,
        *,
        level: int,
        action_generation_id: int,
        delay_sec: float,
        reason: str,
        action_context: dict[str, Any] | None = None,
    ) -> None:
        now = time.monotonic()
        delay = max(0.05, float(delay_sec))
        with self._lock:
            old_timer = self._retry_timer
            old_payload = self._retry_payload
            if (
                old_payload is not None
                and int(old_payload.get("action_generation_id", -1))
                == action_generation_id
            ):
                deadline = self._retry_deadline_monotonic
            else:
                deadline = now + self.retry_max_sec
            if deadline is None or now + delay > deadline:
                self._retry_timer = None
                self._retry_payload = None
                self._retry_deadline_monotonic = None
                abandoned = True
            else:
                payload = {
                    "level": int(level),
                    "action_generation_id": int(action_generation_id),
                    "reason": reason,
                    "scheduled_at": time.time(),
                    "delay_sec": round(delay, 3),
                    "action_context": deepcopy(action_context or {}),
                }
                timer = threading.Timer(delay, self._run_retry)
                timer.daemon = True
                self._retry_timer = timer
                self._retry_payload = payload
                self._retry_deadline_monotonic = deadline
                abandoned = False
        if old_timer:
            old_timer.cancel()
        if abandoned:
            self.event_sink(
                {
                    "type": "warning_action_retry_abandoned",
                    "level": level,
                    "generation_id": action_generation_id,
                    "reason": "retry_deadline_exceeded",
                    "timestamp": time.time(),
                }
            )
            return
        self.event_sink(
            {
                "type": "warning_action_retry_scheduled",
                "level": level,
                "generation_id": action_generation_id,
                "reason": reason,
                "delay_sec": round(delay, 3),
                "timestamp": time.time(),
            }
        )
        timer.start()

    def _run_retry(self) -> None:
        with self._lock:
            payload = deepcopy(self._retry_payload)
            self._retry_timer = None
        if payload is None:
            return
        level = int(payload["level"])
        generation_id = int(payload["action_generation_id"])
        if self._state_level(self.state_provider()) < level:
            self._cancel_retry()
            self.event_sink(
                {
                    "type": "warning_action_retry_abandoned",
                    "level": level,
                    "generation_id": generation_id,
                    "reason": "system_level_lowered",
                    "timestamp": time.time(),
                }
            )
            return
        result = self.trigger(
            source="intervention_control_retry",
            level=level,
            action_generation_id=generation_id,
            **dict(payload.get("action_context") or {}),
        )
        if result.get("ok"):
            self.event_sink(
                {
                    "type": "warning_action_retried",
                    "level": level,
                    "generation_id": generation_id,
                    "warning_event_id": result.get("event_id"),
                    "timestamp": time.time(),
                }
            )
            return
        reason = str(result.get("reason"))
        self.event_sink(
            {
                "type": "warning_action_retry_failed",
                "level": level,
                "generation_id": generation_id,
                **result,
                "timestamp": time.time(),
            }
        )
        if reason in {"phone_audio_unavailable", "warning_cooldown"}:
            delay = (
                float(result.get("remaining_sec", 0.0)) + 0.05
                if reason == "warning_cooldown"
                else self.retry_interval_sec
            )
            self._schedule_retry(
                level=level,
                action_generation_id=generation_id,
                delay_sec=delay,
                reason=reason,
                action_context=dict(payload.get("action_context") or {}),
            )
        else:
            self._cancel_retry()

    def _cancel_retry(self) -> bool:
        with self._lock:
            timer = self._retry_timer
            had_retry = timer is not None or self._retry_payload is not None
            self._retry_timer = None
            self._retry_payload = None
            self._retry_deadline_monotonic = None
        if timer:
            timer.cancel()
        return had_retry

    @staticmethod
    def _state_level(state: str) -> int:
        try:
            return int(str(state).rsplit("_", 1)[-1])
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _load_wav(wav_path: Path) -> tuple[bytes, float]:
        wav_bytes = wav_path.read_bytes()
        with wave.open(str(wav_path), "rb") as wav_file:
            frame_rate = wav_file.getframerate()
            frame_count = wav_file.getnframes()
            if frame_rate <= 0:
                raise wave.Error("invalid WAV frame rate")
            duration_sec = frame_count / frame_rate
        return wav_bytes, duration_sec
