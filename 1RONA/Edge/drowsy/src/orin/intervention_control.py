from __future__ import annotations

"""Window-based drowsiness management without accepted risk levels."""

import time
from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class _TriggerSample:
    timestamp: float
    drowsy: bool


@dataclass(frozen=True)
class _WindowFrame:
    timestamp: float
    valid: bool
    drowsy: bool
    score: float
    # 어느 신호가 이 프레임을 졸음으로 만들었는지. 이게 없으면 창이 졸음으로
    # 판정된 이유를 사후에 알 수 없다 - 2026-08-06 실측에서 정상 상태 운전자가
    # 대화 중에 개입을 받았는데 drowsy_frames 개수만 남아 원인을 짐작만 했다.
    reasons: tuple[str, ...] = ()


class InterventionControl:
    """Manage warning attempts and recovery using independent four-second windows.

    The detector may expose a legacy escalation_level for diagnostics, but
    this controller never copies that value into its action state. A sensitive
    initial M-of-N trigger opens one management session. Once open, only fresh
    frames collected after the latest user/warning/assistant interaction are
    evaluated. Actual warning delivery count selects the warning policy, and
    three consecutive CLEAR windows close the session.
    """

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        rest_area_provider: Callable[[], dict[str, Any] | None] | None = None,
    ):
        cfg = config or {}
        self.clock = clock
        self.rest_area_provider = rest_area_provider

        self.debounce_window_sec = max(
            0.1, float(cfg.get("debounce_window_sec", 2.0))
        )
        self.debounce_ratio = min(
            1.0, max(0.0, float(cfg.get("debounce_ratio", 0.65)))
        )
        self.min_valid_samples = max(1, int(cfg.get("min_valid_samples", 4)))
        self.debounce_min_span_sec = min(
            self.debounce_window_sec,
            max(0.0, float(cfg.get("debounce_min_span_sec", 1.5))),
        )
        # "escalation_level" ties the trigger to the amber overlay the driver
        # sees; "frame_drowsy" is the legacy 65%-of-window frame evidence.
        self.trigger_evidence = str(
            cfg.get("trigger_evidence", "escalation_level_and_immediate")
        )
        self.trigger_evidence_min_level = max(
            1, int(cfg.get("trigger_evidence_min_level", 1))
        )
        # "immediate" drops PERCLOS and slow-blink from the post-warning windows
        # so a recovered driver stops being escalated. "detector_drowsy" is the
        # legacy behaviour that trusted the detector's OR-combined flag.
        self.escalation_evidence = str(
            cfg.get("escalation_evidence", "immediate")
        )
        self.reentry_cooldown_sec = max(
            0.0, float(cfg.get("reentry_cooldown_sec", 5.0))
        )

        self.management_window_sec = max(
            0.1,
            float(
                cfg.get(
                    "management_window_sec",
                    cfg.get("post_warning_window_sec", 4.0),
                )
            ),
        )
        self.management_min_valid_ratio = min(
            1.0, max(0.0, float(cfg.get("management_min_valid_ratio", 0.70)))
        )
        self.management_min_valid_samples = max(
            1,
            int(
                cfg.get(
                    "management_min_valid_samples",
                    cfg.get("post_warning_min_valid_samples", 8),
                )
            ),
        )
        self.management_drowsy_ratio = min(
            1.0, max(0.0, float(cfg.get("management_drowsy_ratio", 0.50)))
        )
        self.management_clear_ratio = min(
            self.management_drowsy_ratio,
            max(0.0, float(cfg.get("management_clear_ratio", 0.15))),
        )
        self.recovery_required_clear_windows = max(
            1, int(cfg.get("recovery_required_clear_windows", 3))
        )
        # Which delivered intervention hands rest-stop guidance to the phone
        # app (push notification + map navigation intent). Fires once per
        # management session, after that warning starts playing.
        self.rest_stop_guidance_index = max(
            1, int(cfg.get("rest_stop_guidance_index", 3))
        )
        # 몇 번째 개입에서 비상 연락처로 전화를 걸게 할지. 0 이면 끄고, 번호가
        # 비어 있어도 끈다 - 시연에서 실수로 아무 번호에 걸리는 것을 막는다.
        # 휴게소 안내와 같은 시점(경고 재생 완료 후)에 한 번만 발행한다.
        self.emergency_call_index = max(
            0, int(cfg.get("emergency_call_index", 0))
        )
        self.emergency_call_number = str(
            cfg.get("emergency_call_number", "") or ""
        ).strip()
        self.emergency_call_label = str(
            cfg.get("emergency_call_label", "") or ""
        ).strip()
        # 앱이 바로 걸지(ACTION_CALL, CALL_PHONE 권한 필요) 다이얼러만 띄울지
        # (ACTION_DIAL, 권한 불필요). 기본은 안전한 쪽.
        self.emergency_call_mode = (
            "call"
            if str(cfg.get("emergency_call_mode", "dial")).strip().lower() == "call"
            else "dial"
        )
        self._emergency_call_session: int | None = None

        self.short_eye_closed_sec = max(
            0.0, float(cfg.get("drowsy_eye_closed_sec", 0.50))
        )
        self.short_perclos_threshold = min(
            1.0, max(0.0, float(cfg.get("drowsy_perclos_threshold", 0.20)))
        )
        self.severe_eye_closed_sec = max(
            self.short_eye_closed_sec,
            float(cfg.get("severe_eye_closed_sec", 3.0)),
        )
        # Turning severe off keeps `severe_eye_closed_sec` as the drowsy-score
        # normaliser while removing the immediate-alarm shortcut, so trigger
        # sensitivity is unchanged and every warning goes through the windows.
        self.severe_enabled = bool(cfg.get("severe_enabled", True))
        self.severe_head_drop_enabled = bool(
            cfg.get("severe_head_drop_enabled", True)
        )
        self.severe_alarm_cooldown_sec = max(
            0.0, float(cfg.get("severe_alarm_cooldown_sec", 4.0))
        )

        self._trigger_samples: deque[_TriggerSample] = deque()
        self._window_frames: deque[_WindowFrame] = deque()
        self._last_frame_identity: tuple[str, Any] | None = None
        self._last_management_finished_at = float("-inf")
        self._last_severe_alarm_at = float("-inf")
        self._action_generation = 0

        self.model_level = 0
        self.management_active = False
        self.management_session_id = 0
        self.management_started_at: float | None = None
        self.intervention_count = 0
        self.recovery_clear_count = 0
        self.conversation_active = False
        self.recovery_state = "IDLE"
        self.sensor_state = "WAITING"
        self.active_action: dict[str, Any] | None = None
        self.pending_action: dict[str, Any] | None = None
        self.observation_window_start_at: float | None = None
        self.next_evaluation_at: float | None = None
        self.last_user_speech_end_at: float | None = None
        self.last_tts_playback_end_at: float | None = None
        self.last_window_result: str | None = None
        self.last_window_observation: dict[str, Any] | None = None
        self.last_required_action: str | None = None
        self.recent_required_actions: deque[str] = deque(maxlen=3)
        self._user_speech_id: str | None = None
        self._assistant_playback_id: str | None = None
        self._user_speech_active = False
        self._assistant_playback_active = False
        self._rest_stop_guidance_session: int | None = None

    @property
    def accepted_level(self) -> int:
        """Deprecated UI/audio adapter; never used for management decisions."""
        count = self.intervention_count
        if self.pending_action is not None:
            count = max(count, int(self.pending_action["intervention_index"]))
        return min(3, max(0, count))

    @property
    def pending_level(self) -> int | None:
        if self.pending_action is None:
            return None
        return min(3, int(self.pending_action["intervention_index"]))

    def _trigger_positive(
        self, frame_drowsy: bool, legacy_level: int, immediate: bool
    ) -> bool:
        """What counts as evidence for opening a management session.

        The overlay turns amber at escalation_level >= 1, so the level has to be
        part of the test or "amber, then a warning one span later" stops holding.
        The detector never brings that level back down on its own though: it was
        observed pinned at 3 with every frame signal off, which made the trigger
        permanently satisfied and reopened a session 5s (reentry_cooldown_sec)
        after each recovery — 2026-08-05 13:12:35 finished, 13:12:40 reopened,
        then escalated to eight warnings on an alert driver.

        So the default also requires evidence that clears on recovery. Amber is
        still necessary, never sufficient.

        - escalation_level_and_immediate: amber AND a live drowsy sign (default)
        - escalation_level:               amber alone (pre-2026-08-05)
        - frame_drowsy:                   window frame evidence (legacy)
        """
        if self.trigger_evidence == "frame_drowsy":
            return bool(frame_drowsy)
        if legacy_level < self.trigger_evidence_min_level:
            return False
        if self.trigger_evidence == "escalation_level":
            return True
        return bool(immediate)

    @staticmethod
    def select_required_action(intervention_count: int) -> str:
        if intervention_count <= 1:
            return "INITIAL_ALERT"
        if intervention_count == 2:
            return "DIRECT_REMINDER"
        if intervention_count == 3:
            return "STRONG_REST_RECOMMENDATION"
        return "REST_STOP_GUIDANCE"

    def update(self, status: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
        now = self.clock()
        events: list[dict[str, Any]] = []
        legacy_level = max(
            0, min(3, int(status.get("escalation_level", 0) or 0))
        )
        valid = self._frame_valid(status)
        is_new_frame = self._is_new_detector_frame(status)

        sensor_state = self._sensor_state(status)
        if sensor_state != self.sensor_state:
            events.append(
                {
                    "type": "sensor_state_changed",
                    "from": self.sensor_state,
                    "to": sensor_state,
                }
            )
            self.sensor_state = sensor_state

        if is_new_frame and valid and legacy_level != self.model_level:
            events.append(
                {
                    "type": "model_level_changed",
                    "from": self.model_level,
                    "to": legacy_level,
                    "diagnostic_only": True,
                }
            )
            self.model_level = legacy_level

        if is_new_frame:
            drowsy, score = self._frame_drowsy(status, valid=valid)
            if self.management_active:
                if self._can_collect_window():
                    frame_reasons: tuple[str, ...] = ()
                    if valid and drowsy:
                        frame_reasons = self._immediate_reasons(status)
                        if not frame_reasons:
                            # detector_drowsy 모드에서 PERCLOS/느린 눈깜빡임으로
                            # 판정된 경우. 즉각 신호가 없으므로 구분해서 남긴다.
                            frame_reasons = ("detector_drowsy",)
                    self._window_frames.append(
                        _WindowFrame(
                            now,
                            valid,
                            drowsy if valid else False,
                            score,
                            frame_reasons,
                        )
                    )
                    events.append(self._window_metric_event())
            elif valid:
                self._trigger_samples.append(
                    _TriggerSample(
                        now,
                        self._trigger_positive(
                            drowsy,
                            legacy_level,
                            self._immediate_evidence(status),
                        ),
                    )
                )
                self._trim_trigger_samples(now)

            if valid and self._severe(status):
                events.extend(self._handle_severe_event(now))

        if not self.management_active and valid and is_new_frame:
            reason = self._initial_trigger_reason(now, status)
            if reason is not None:
                events.extend(
                    self._start_management_session(
                        reason=reason,
                        severe=reason == "severe_initial_trigger",
                    )
                )

        if (
            self.management_active
            and self._can_collect_window()
            and self.next_evaluation_at is not None
            and now + 1e-9 >= self.next_evaluation_at
        ):
            events.extend(self._evaluate_management_window(now))

        return self.accepted_level, self._stamp(events)

    def start_action(
        self,
        *,
        level: int,
        warning_event_id: int,
        generation_id: int | None = None,
        management_session_id: int | None = None,
        required_action: str | None = None,
        intervention_index: int | None = None,
    ) -> list[dict[str, Any]]:
        """Commit intervention_count only after phone warning playback starts."""
        if not self.management_active or self.pending_action is None:
            return []
        pending = self.pending_action
        if (
            generation_id is not None
            and int(generation_id) != int(pending["generation_id"])
        ):
            return []
        if (
            management_session_id is not None
            and int(management_session_id) != self.management_session_id
        ):
            return []
        if (
            intervention_index is not None
            and int(intervention_index) != int(pending["intervention_index"])
        ):
            return []
        if (
            required_action is not None
            and str(required_action) != str(pending["required_action"])
        ):
            return []
        queued_event_id = pending.get("warning_event_id")
        if queued_event_id is not None and int(warning_event_id) != int(
            queued_event_id
        ):
            return []

        now = self.clock()
        self.pending_action = None
        self.intervention_count = int(pending["intervention_index"])
        self.recovery_clear_count = 0
        self.last_required_action = str(pending["required_action"])
        self.recent_required_actions.append(self.last_required_action)
        self.active_action = {
            "action_id": f"warning-{warning_event_id}",
            "warning_event_id": int(warning_event_id),
            "audio_level": int(level),
            "generation_id": int(pending["generation_id"]),
            "management_session_id": self.management_session_id,
            "management_elapsed_sec": (
                None
                if self.management_started_at is None
                else round(max(0.0, now - self.management_started_at), 3)
            ),
            "intervention_index": self.intervention_count,
            "required_action": self.last_required_action,
            "severe": bool(pending.get("severe", False)),
            "state": "ACTIVE",
            "started_monotonic": now,
        }
        self.recovery_state = "ACTION_ACTIVE"
        self._clear_observation()
        events = [
            {
                "type": "intervention_delivered",
                **deepcopy(self.active_action),
                "intervention_count": self.intervention_count,
            },
            {"type": "warning_action_started", **deepcopy(self.active_action)},
        ]
        return self._stamp(events)

    def _emergency_call_event(self) -> dict[str, Any] | None:
        """Tell the phone app to place (or offer) a call to the emergency contact.

        Same shape and timing as rest-stop guidance: once per management session,
        after the configured intervention finished playing. The app dedupes on
        call_id.

        Audio does not conflict any more. Warning speech goes to the doll speaker
        over USB and the microphone is the Orin's own webcam, so a phone call
        taking audio focus leaves detection and conversation running.
        """
        if self.emergency_call_index <= 0:
            return None
        if not self.emergency_call_number:
            # 번호가 없으면 발행하지 않는다. 앱이 빈 번호로 다이얼러를 띄우면
            # 시연 중에 무엇이 잘못됐는지 알기 어렵다.
            return None
        if self.intervention_count != self.emergency_call_index:
            return None
        if self._emergency_call_session == self.management_session_id:
            return None
        self._emergency_call_session = self.management_session_id
        return {
            # 앱 계약(2026-08-09): type 은 "emergency_call", 번호는
            # "phone_number". 나머지 필드는 우리 진단·중복방지용이며 앱은
            # 무시한다. 하이픈 유무는 앱이 알아서 처리한다.
            "type": "emergency_call",
            "phone_number": self.emergency_call_number,
            "call_id": f"{self.management_session_id}-{self.intervention_count}",
            "management_session_id": self.management_session_id,
            "intervention_count": self.intervention_count,
            "required_action": self.last_required_action,
            "number": self.emergency_call_number,
            "label": self.emergency_call_label or None,
            # "call" = 바로 발신, "dial" = 다이얼러에 채워서 사용자가 누른다.
            "mode": self.emergency_call_mode,
        }

    def _rest_stop_guidance_event(self) -> dict[str, Any] | None:
        """Tell the phone app to push-notify and start rest-stop navigation.

        Emitted once per management session, after the configured intervention
        finished playing. The app dedupes on guidance_id.
        """
        if self.intervention_count != self.rest_stop_guidance_index:
            return None
        if self._rest_stop_guidance_session == self.management_session_id:
            return None
        self._rest_stop_guidance_session = self.management_session_id
        rest_area = None
        if self.rest_area_provider is not None:
            try:
                provided = self.rest_area_provider()
                if isinstance(provided, dict):
                    rest_area = deepcopy(provided)
            except Exception as exc:  # provider failure must not stop warnings
                rest_area = {
                    "available": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
        # The provider hands back diagnostics plus a ready-made navigation
        # block. Lift it to the top level: the phone app reads one field to
        # decide, and a blocked block carries no coordinates to misuse.
        navigation = {"allowed": False, "blocked_reason": "rest_area_missing"}
        if isinstance(rest_area, dict):
            lifted = rest_area.pop("navigation", None)
            if isinstance(lifted, dict):
                navigation = lifted
        return {
            "type": "rest_stop_guidance_started",
            "guidance_id": (
                f"guidance-{self.management_session_id}"
                f"-{self.intervention_count}"
            ),
            "management_session_id": self.management_session_id,
            "intervention_index": self.intervention_count,
            "required_action": self.last_required_action,
            "navigation": navigation,
            "rest_area": rest_area,
        }

    def queue_action(
        self,
        *,
        level: int,
        warning_event_id: int,
        generation_id: int | None = None,
        management_session_id: int | None = None,
        required_action: str | None = None,
        intervention_index: int | None = None,
    ) -> list[dict[str, Any]]:
        """Bind a phone audio event without counting it as delivered yet."""
        if not self.management_active or self.pending_action is None:
            return []
        pending = self.pending_action
        checks = (
            (generation_id, pending["generation_id"], int),
            (management_session_id, self.management_session_id, int),
            (required_action, pending["required_action"], str),
            (intervention_index, pending["intervention_index"], int),
        )
        if any(
            supplied is not None and cast(supplied) != cast(expected)
            for supplied, expected, cast in checks
        ):
            return []
        existing = pending.get("warning_event_id")
        if existing is not None and int(existing) != int(warning_event_id):
            return []
        pending["warning_event_id"] = int(warning_event_id)
        pending["audio_level"] = int(level)
        return self._stamp(
            [
                {
                    "type": "intervention_delivery_queued",
                    **deepcopy(pending),
                    "intervention_count": self.intervention_count,
                }
            ]
        )

    def complete_action(
        self, *, level: int | None = None, reason: str = "completed"
    ) -> list[dict[str, Any]]:
        if not self.active_action:
            pending = self.pending_action
            if pending is None or pending.get("warning_event_id") is None:
                return []
            if level is not None and int(pending["audio_level"]) != int(level):
                return []
            # The WAV left Orin but no phone playback-start ACK arrived. Do
            # not count an unconfirmed warning, and do not leave management
            # permanently stuck in WAITING_ACTION.
            now = self.clock()
            failed = deepcopy(pending)
            self.pending_action = None
            self.last_tts_playback_end_at = now
            self._start_observation(now)
            return self._stamp(
                [
                    {
                        "type": "intervention_delivery_unconfirmed",
                        **failed,
                        "intervention_count": self.intervention_count,
                        "reason": reason,
                    },
                    self._observation_started_event(
                        source="unconfirmed_warning_ended",
                        interaction_end_at=now,
                    ),
                ]
            )
        if level is not None and int(self.active_action["audio_level"]) != int(level):
            return []
        now = self.clock()
        action = self.active_action
        self.active_action = None
        self.last_tts_playback_end_at = now
        self._start_observation(now)
        events = [
            {
                "type": "warning_action_finished",
                "action_id": action["action_id"],
                "audio_level": action["audio_level"],
                "generation_id": action["generation_id"],
                "management_session_id": self.management_session_id,
                "intervention_count": self.intervention_count,
                "required_action": action["required_action"],
                "reason": reason,
            },
            self._observation_started_event(
                source="warning_playback_ended",
                interaction_end_at=now,
            ),
        ]
        # Hand navigation over only after the spoken warning finished. Naver Map
        # takes over the whole screen, which backgrounds the WebView and grabs
        # audio focus — launching it at playback start cut the sentence off.
        guidance = self._rest_stop_guidance_event()
        if guidance is not None:
            events.append(guidance)
        call = self._emergency_call_event()
        if call is not None:
            events.append(call)
        return self._stamp(events)

    def user_speech_started(self, interaction_id: str | None = None) -> list[dict[str, Any]]:
        if (
            self.conversation_active
            and interaction_id is not None
            and interaction_id == self._user_speech_id
        ):
            return []
        self._user_speech_active = True
        self.conversation_active = True
        self._user_speech_id = interaction_id
        self._clear_observation()
        self.recovery_state = (
            "INTERACTION_ACTIVE" if self.management_active else self.recovery_state
        )
        return self._stamp(
            [
                {
                    "type": "management_observation_paused",
                    "reason": "user_speech_started",
                    "management_session_id": self.management_session_id,
                }
            ]
            if self.management_active
            else []
        )

    def user_speech_ended(self, interaction_id: str | None = None) -> list[dict[str, Any]]:
        if (
            interaction_id is not None
            and self._user_speech_id is not None
            and interaction_id != self._user_speech_id
        ):
            return []
        now = self.clock()
        self._user_speech_active = False
        self.conversation_active = self._assistant_playback_active
        self._user_speech_id = None
        self.last_user_speech_end_at = now
        if not self.management_active:
            return []
        if self.conversation_active:
            return []
        self.recovery_clear_count = 0
        self._start_observation(now)
        return self._stamp(
            [
                self._observation_started_event(
                    source="user_speech_ended",
                    interaction_end_at=now,
                )
            ]
        )

    def assistant_playback_started(
        self, interaction_id: str | None = None
    ) -> list[dict[str, Any]]:
        self._assistant_playback_active = True
        self.conversation_active = True
        self._assistant_playback_id = interaction_id
        self._clear_observation()
        self.recovery_state = (
            "INTERACTION_ACTIVE" if self.management_active else self.recovery_state
        )
        return self._stamp(
            [
                {
                    "type": "management_observation_paused",
                    "reason": "assistant_playback_started",
                    "management_session_id": self.management_session_id,
                }
            ]
            if self.management_active
            else []
        )

    def assistant_playback_ended(
        self,
        interaction_id: str | None = None,
        *,
        interrupted: bool = False,
    ) -> list[dict[str, Any]]:
        if (
            interaction_id is not None
            and self._assistant_playback_id is not None
            and interaction_id != self._assistant_playback_id
        ):
            return []
        now = self.clock()
        self._assistant_playback_active = False
        self.conversation_active = self._user_speech_active
        self._assistant_playback_id = None
        self.last_tts_playback_end_at = now
        if not self.management_active:
            return []
        if self.conversation_active:
            return []
        self.recovery_clear_count = 0
        self._start_observation(now)
        return self._stamp(
            [
                self._observation_started_event(
                    source=(
                        "assistant_playback_interrupted"
                        if interrupted
                        else "assistant_playback_ended"
                    ),
                    interaction_end_at=now,
                )
            ]
        )

    def snapshot(self) -> dict[str, Any]:
        now = self.clock()
        trigger = list(self._trigger_samples)
        trigger_ratio = (
            sum(sample.drowsy for sample in trigger) / len(trigger)
            if trigger
            else 0.0
        )
        window = self._window_summary()
        return {
            "management_active": self.management_active,
            "management_session_id": self.management_session_id,
            "management_elapsed_sec": (
                None
                if self.management_started_at is None
                else round(max(0.0, now - self.management_started_at), 3)
            ),
            "intervention_count": self.intervention_count,
            "recovery_clear_count": self.recovery_clear_count,
            "conversation_active": self.conversation_active,
            "observation_window_start_at": self.observation_window_start_at,
            "next_evaluation_at": self.next_evaluation_at,
            "next_evaluation_in_sec": (
                None
                if self.next_evaluation_at is None
                else round(max(0.0, self.next_evaluation_at - now), 3)
            ),
            "last_user_speech_end_at": self.last_user_speech_end_at,
            "last_tts_playback_end_at": self.last_tts_playback_end_at,
            "last_window_result": self.last_window_result,
            "last_window_observation": deepcopy(self.last_window_observation),
            "required_action": self.last_required_action,
            "next_required_action": self.select_required_action(
                self.intervention_count + 1
            ),
            "recent_required_actions": list(self.recent_required_actions),
            "pending_action": deepcopy(self.pending_action),
            "active_action": deepcopy(self.active_action),
            "recovery_state": self.recovery_state,
            "sensor_state": self.sensor_state,
            "window_policy": {
                "evidence": self.escalation_evidence,
                "window_sec": self.management_window_sec,
                "min_valid_ratio": self.management_min_valid_ratio,
                "min_valid_samples": self.management_min_valid_samples,
                "drowsy_ratio_threshold": self.management_drowsy_ratio,
                "clear_ratio_threshold": self.management_clear_ratio,
                "required_consecutive_clear_windows": (
                    self.recovery_required_clear_windows
                ),
                **window,
            },
            "initial_trigger": {
                "window_sec": self.debounce_window_sec,
                "ratio": self.debounce_ratio,
                "min_span_sec": self.debounce_min_span_sec,
                "observed_span_sec": round(self._trigger_span(), 3),
                "valid_samples": len(trigger),
                "positive_ratio": round(trigger_ratio, 6),
                "min_valid_samples": self.min_valid_samples,
                "reentry_cooldown_sec": self.reentry_cooldown_sec,
                "evidence": self.trigger_evidence,
                "evidence_min_level": self.trigger_evidence_min_level,
                # 0.0~1.0. The overlay can render this as "amber -> warning"
                # progress instead of leaving the driver guessing.
                "span_progress": round(
                    min(
                        1.0,
                        self._trigger_span()
                        / max(self.debounce_min_span_sec, 1e-9),
                    ),
                    4,
                ),
            },
            "severe_policy": {
                "enabled": self.severe_enabled,
                "eye_closed_sec": self.severe_eye_closed_sec,
                "head_drop_enabled": self.severe_head_drop_enabled,
                "cooldown_sec": self.severe_alarm_cooldown_sec,
            },
            "model_level": self.model_level,
            "accepted_level": self.accepted_level,
            "risk_level": self.accepted_level,
            "generation_id": self._action_generation,
            "pending_level": self.pending_level,
            "post_warning": {
                "window_sec": self.management_window_sec,
                "min_valid_samples": self.management_min_valid_samples,
                "escalate_ratio": self.management_drowsy_ratio,
                "recover_ratio": self.management_clear_ratio,
                "valid_samples": window["valid_frames"],
                "observed_span_sec": window["elapsed_sec"],
                "last_observation": deepcopy(self.last_window_observation),
            },
        }

    def _start_management_session(
        self, *, reason: str, severe: bool
    ) -> list[dict[str, Any]]:
        self.management_active = True
        self.management_session_id += 1
        self.management_started_at = self.clock()
        self.intervention_count = 0
        self.recovery_clear_count = 0
        self.last_window_result = None
        self.last_window_observation = None
        self.last_required_action = None
        self.recent_required_actions.clear()
        self._trigger_samples.clear()
        self._clear_observation()
        self.recovery_state = (
            "INTERACTION_ACTIVE" if self.conversation_active else "WAITING_ACTION"
        )
        events = [
            {
                "type": "drowsiness_management_started",
                "management_session_id": self.management_session_id,
                "reason": reason,
                "conversation_active": self.conversation_active,
            }
        ]
        if not self.conversation_active:
            events.extend(self._request_intervention(severe=severe, reason=reason))
        return events

    def _finish_management_session(
        self, now: float, observation: dict[str, Any]
    ) -> list[dict[str, Any]]:
        session_id = self.management_session_id
        intervention_count = self.intervention_count
        self.management_active = False
        self.management_started_at = None
        self.intervention_count = 0
        self.recovery_clear_count = 0
        self.pending_action = None
        self.active_action = None
        self.recovery_state = "RECOVERED"
        self._trigger_samples.clear()
        self._clear_observation()
        self.last_window_result = "CLEAR"
        self.last_window_observation = deepcopy(observation)
        self._last_management_finished_at = now
        return [
            {
                "type": "drowsiness_management_finished",
                "management_session_id": session_id,
                "reason": "three_consecutive_clear_windows",
                "interventions_delivered": intervention_count,
                **observation,
            }
        ]

    def _request_intervention(
        self, *, severe: bool, reason: str
    ) -> list[dict[str, Any]]:
        if self.pending_action is not None or self.active_action is not None:
            return []
        intervention_index = self.intervention_count + 1
        required_action = self.select_required_action(intervention_index)
        self._action_generation += 1
        audio_level = 3 if severe else min(3, intervention_index)
        self.pending_action = {
            "generation_id": self._action_generation,
            "management_session_id": self.management_session_id,
            "intervention_index": intervention_index,
            "required_action": required_action,
            "audio_level": audio_level,
            "severe": severe,
            "reason": reason,
        }
        self.recovery_state = "WAITING_ACTION"
        self._clear_observation()
        return [
            {
                "type": "management_intervention_requested",
                **deepcopy(self.pending_action),
                "intervention_count": self.intervention_count,
            },
            {
                "type": "warning_action_requested",
                "level": audio_level,
                **deepcopy(self.pending_action),
            },
        ]

    def _evaluate_management_window(self, now: float) -> list[dict[str, Any]]:
        observation = self._window_summary()
        result = self._classify_window(observation)
        observation["result"] = result
        observation["management_session_id"] = self.management_session_id
        observation["intervention_count"] = self.intervention_count
        observation["recovery_clear_count_before"] = self.recovery_clear_count
        self.last_window_result = result
        self.last_window_observation = deepcopy(observation)
        events: list[dict[str, Any]] = [
            {"type": "management_window_evaluated", **deepcopy(observation)}
        ]

        if result == "DROWSY":
            self.recovery_clear_count = 0
            events.extend(
                self._request_intervention(
                    severe=False,
                    reason="four_second_window_drowsy",
                )
            )
            return events

        if result == "CLEAR":
            self.recovery_clear_count += 1
            events.append(
                {
                    "type": "recovery_clear_window_counted",
                    "management_session_id": self.management_session_id,
                    "recovery_clear_count": self.recovery_clear_count,
                    "required_clear_windows": self.recovery_required_clear_windows,
                }
            )
            if self.recovery_clear_count >= self.recovery_required_clear_windows:
                events.extend(self._finish_management_session(now, observation))
                return events
        else:
            self.recovery_clear_count = 0

        self._start_observation(now)
        events.append(
            self._observation_started_event(
                source=f"previous_window_{result.lower()}",
                interaction_end_at=now,
            )
        )
        return events

    def _handle_severe_event(self, now: float) -> list[dict[str, Any]]:
        if not self.management_active:
            return []
        events = [
            {
                "type": "severe_drowsiness_detected",
                "management_session_id": self.management_session_id,
                "conversation_active": self.conversation_active,
            }
        ]
        if (
            self.pending_action is not None
            or self.active_action is not None
            or now - self._last_severe_alarm_at < self.severe_alarm_cooldown_sec
        ):
            return events
        self._last_severe_alarm_at = now
        self.recovery_clear_count = 0
        events.extend(
            self._request_intervention(
                severe=True,
                reason="severe_drowsiness_event",
            )
        )
        return events

    def _initial_trigger_reason(
        self, now: float, status: dict[str, Any]
    ) -> str | None:
        if now - self._last_management_finished_at < self.reentry_cooldown_sec:
            return None
        if self._severe(status):
            return "severe_initial_trigger"
        samples = list(self._trigger_samples)
        if (
            len(samples) < self.min_valid_samples
            or self._trigger_span() + 1e-9 < self.debounce_min_span_sec
        ):
            return None
        ratio = sum(sample.drowsy for sample in samples) / len(samples)
        return "initial_trigger_m_of_n" if ratio >= self.debounce_ratio else None

    def _start_observation(self, interaction_end_at: float) -> None:
        self._window_frames.clear()
        self.observation_window_start_at = interaction_end_at
        self.next_evaluation_at = interaction_end_at + self.management_window_sec
        self.recovery_state = "OBSERVING"

    def _clear_observation(self) -> None:
        self._window_frames.clear()
        self.observation_window_start_at = None
        self.next_evaluation_at = None

    def _can_collect_window(self) -> bool:
        return bool(
            self.management_active
            and not self.conversation_active
            and self.pending_action is None
            and self.active_action is None
            and self.observation_window_start_at is not None
            and self.next_evaluation_at is not None
        )

    def _classify_window(self, observation: dict[str, Any]) -> str:
        if (
            observation["valid_frames"] < self.management_min_valid_samples
            or observation["valid_ratio"] < self.management_min_valid_ratio
        ):
            return "UNKNOWN"
        ratio = float(observation["drowsy_ratio"])
        if ratio >= self.management_drowsy_ratio:
            return "DROWSY"
        if ratio <= self.management_clear_ratio:
            return "CLEAR"
        return "UNCERTAIN"

    def _window_summary(self) -> dict[str, Any]:
        frames = list(self._window_frames)
        valid = [frame for frame in frames if frame.valid]
        drowsy_count = sum(frame.drowsy for frame in valid)
        total = len(frames)
        valid_count = len(valid)
        elapsed = (
            0.0
            if self.observation_window_start_at is None
            else max(0.0, self.clock() - self.observation_window_start_at)
        )
        # 어느 신호가 이 창을 졸음으로 밀었는지. 개수만 있으면 튜닝이 짐작이 된다.
        reason_counts: dict[str, int] = {}
        sole_reason_counts: dict[str, int] = {}
        for frame in valid:
            if not frame.drowsy:
                continue
            for reason in frame.reasons:
                reason_counts[reason] = reason_counts.get(reason, 0) + 1
            if len(frame.reasons) == 1:
                only = frame.reasons[0]
                sole_reason_counts[only] = sole_reason_counts.get(only, 0) + 1
        return {
            "total_frames": total,
            "valid_frames": valid_count,
            "invalid_frames": total - valid_count,
            "valid_ratio": round(valid_count / total, 6) if total else 0.0,
            "drowsy_frames": drowsy_count,
            "drowsy_ratio": (
                round(drowsy_count / valid_count, 6) if valid_count else 0.0
            ),
            "elapsed_sec": round(elapsed, 6),
            "drowsy_reasons": reason_counts,
            # 단독 근거 집계. 예: nod만 100%면 대화 중 머리 움직임을 끄덕임으로
            # 오판하고 있다는 뜻이다.
            "drowsy_sole_reasons": sole_reason_counts,
        }

    def _window_metric_event(self) -> dict[str, Any]:
        return {
            "type": "management_window_metric",
            "management_session_id": self.management_session_id,
            **self._window_summary(),
        }

    def _observation_started_event(
        self, *, source: str, interaction_end_at: float
    ) -> dict[str, Any]:
        return {
            "type": "management_observation_started",
            "management_session_id": self.management_session_id,
            "source": source,
            "interaction_end_monotonic": interaction_end_at,
            "window_sec": self.management_window_sec,
            "next_evaluation_monotonic": self.next_evaluation_at,
        }

    def _immediate_reasons(self, status: dict[str, Any]) -> tuple[str, ...]:
        """Drowsy signs that clear as soon as the driver recovers.

        Excludes PERCLOS and slow-blink rate: both are rolling accumulators that
        stay high long after the eyes reopen.

        Returns which signals fired, not just whether any did. Window metrics
        record these so a window judged DROWSY can be explained after the fact.
        """
        reasons: list[str] = []
        if (
            max(float(status.get("eye_closed_duration", 0.0)), 0.0)
            >= self.short_eye_closed_sec
        ):
            reasons.append("eye_closed")
        if bool(status.get("yawning", False)):
            reasons.append("yawning")
        if bool(status.get("nod_active", False)):
            reasons.append("nod")
        if bool(status.get("looking_away", False)):
            reasons.append("looking_away")
        if bool(status.get("occluded_head_drop", False)):
            reasons.append("head_drop")
        return tuple(reasons)

    def _immediate_evidence(self, status: dict[str, Any]) -> bool:
        return bool(self._immediate_reasons(status))

    def _frame_drowsy(
        self, status: dict[str, Any], *, valid: bool
    ) -> tuple[bool, float]:
        if not valid:
            return False, 0.0
        eye_duration = max(float(status.get("eye_closed_duration", 0.0)), 0.0)
        perclos = min(max(float(status.get("perclos", 0.0)), 0.0), 1.0)
        yawning = bool(status.get("yawning", False))
        nod = bool(status.get("nod_active", False))
        looking_away = bool(status.get("looking_away", False))
        head_drop = bool(status.get("occluded_head_drop", False))
        # Escalation asks "is the driver drowsy right now", so it reads only
        # signals that clear as soon as the driver recovers. PERCLOS is a 30s
        # rolling ratio (config.yaml perclos_window_seconds): eight seconds of
        # closed eyes holds it above 0.2 for a further ~70s, which on 2026-08-06
        # drove five extra warnings while the driver was already alert and made
        # recovery unreachable (CLEAR needs drowsy_ratio <= 0.15).
        #
        # The detector's own `drowsy` flag ORs PERCLOS and slow-blink rate in, so
        # it cannot be used here either. Accumulated evidence still opens the
        # session: the initial trigger reads escalation_level.
        immediate = self._immediate_evidence(status)
        if self.escalation_evidence == "detector_drowsy":
            derived = bool(immediate or perclos >= self.short_perclos_threshold)
            drowsy = bool(status.get("drowsy", derived))
        else:
            drowsy = immediate
        score = (
            0.30 * min(eye_duration / self.severe_eye_closed_sec, 1.0)
            + 0.25 * perclos
            + 0.15 * float(yawning)
            + 0.10 * float(nod)
            + 0.10 * float(looking_away)
            + 0.10 * float(head_drop)
        )
        return drowsy, round(score, 6)

    def _severe(self, status: dict[str, Any]) -> bool:
        if not self.severe_enabled:
            return False
        if not self._frame_valid(status):
            return False
        return bool(
            float(status.get("eye_closed_duration", 0.0))
            >= self.severe_eye_closed_sec
            or (
                self.severe_head_drop_enabled
                and bool(status.get("occluded_head_drop", False))
            )
        )

    @staticmethod
    def _frame_valid(status: dict[str, Any]) -> bool:
        return bool(
            status.get("face_found", False)
            and status.get(
                "metrics_valid",
                status.get("intervention_valid", False),
            )
        )

    @staticmethod
    def _sensor_state(status: dict[str, Any]) -> str:
        if InterventionControl._frame_valid(status):
            return "OK"
        if not status.get("face_found", False):
            return "NO_FACE"
        return "LOW_QUALITY"

    def _is_new_detector_frame(self, status: dict[str, Any]) -> bool:
        identity: tuple[str, Any] | None = None
        if status.get("_decision_monotonic_ns") is not None:
            identity = ("decision", status.get("_decision_monotonic_ns"))
        elif status.get("timestamp") is not None:
            identity = ("timestamp", status.get("timestamp"))
        if identity is None:
            return True
        if identity == self._last_frame_identity:
            return False
        self._last_frame_identity = identity
        return True

    def _trim_trigger_samples(self, now: float) -> None:
        while (
            self._trigger_samples
            and now - self._trigger_samples[0].timestamp
            > self.debounce_window_sec
        ):
            self._trigger_samples.popleft()

    def _trigger_span(self) -> float:
        if len(self._trigger_samples) < 2:
            return 0.0
        return max(
            0.0,
            self._trigger_samples[-1].timestamp
            - self._trigger_samples[0].timestamp,
        )

    @staticmethod
    def _stamp(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        timestamp = time.time()
        for event in events:
            event.setdefault("timestamp", timestamp)
        return events
