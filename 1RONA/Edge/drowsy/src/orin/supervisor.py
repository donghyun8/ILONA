from __future__ import annotations

"""졸음 감지 결과를 정책 상태머신과 Orin 액션으로 연결한다."""

import logging
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml
import numpy as np

from .actions import ActionRegistry
from .audio import AudioOutput
from .intervention_control import InterventionControl
from .state_machine import ConfigurableStateMachine
from .voice_bridge import VoiceBridge

logger = logging.getLogger(__name__)
_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    return value


class OrinSupervisor:
    def __init__(
        self,
        config_path: str | Path,
        status_provider,
        *,
        rest_area_provider=None,
    ):
        self.config_path = Path(config_path)
        self.status_provider = status_provider
        self.rest_area_provider = rest_area_provider
        self._events: deque[dict[str, Any]] = deque(maxlen=100)
        self._events_lock = threading.Lock()
        self._event_subscribers: set[Callable[[dict[str, Any]], None]] = set()
        self._event_sequence = 0
        self._performance_lock = threading.Lock()
        self._latency_samples: dict[str, deque[float]] = {
            "state_machine_update": deque(maxlen=900),
            "decision_to_state": deque(maxlen=900),
            "event_to_phone_ack": deque(maxlen=300),
            "event_to_audio_schedule": deque(maxlen=300),
        }
        self._last_measured_decision_ns: int | None = None
        self._machine_lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_detector_status: dict[str, Any] | None = None
        self._last_machine_snapshot: dict[str, Any] | None = None
        self._event_log_path: Path | None = None
        self._event_log_lock = threading.Lock()
        self._conversation_activity_lock = threading.Lock()
        self._conversation_activity_until = float("-inf")
        self._conversation_activity_last_event: str | None = None
        self._conversation_activity_hold_sec = 12.0
        self._load_components()

    def _load_config(self) -> dict[str, Any]:
        data = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        return _expand_env(data)

    def _load_components(self) -> None:
        self.config = self._load_config()
        self.audio = AudioOutput(self.config.get("audio", {}))
        self.voice = VoiceBridge(self.config.get("voice", {}), self.audio)
        self.actions = ActionRegistry(self.audio, self.voice, self._record_event)
        self.intervention_control = InterventionControl(
            self.config.get("intervention_control", {}),
            rest_area_provider=self.rest_area_provider,
        )
        self._conversation_activity_hold_sec = max(
            0.0,
            float(
                self.config.get("intervention_control", {}).get(
                    "conversation_activity_hold_sec", 12.0
                )
            ),
        )
        raw_log_path = self.config.get("runtime", {}).get("event_log_path")
        self._event_log_path = Path(
            os.path.expandvars(
                str(
                    raw_log_path
                    or os.environ.get(
                        "ILONA_INTERVENTION_EVENT_LOG",
                        "logs/intervention_events.jsonl",
                    )
                )
            )
        ).expanduser()
        self.machine = ConfigurableStateMachine(self.config["policy"], self.actions.execute)
        self.poll_interval = float(self.config.get("runtime", {}).get("poll_interval_sec", 0.1))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.audio.start()
        self.voice.start()
        self.machine.start({"risk_level": 0})
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="orin-supervisor", daemon=True)
        self._thread.start()
        logger.info("Orin supervisor 시작: policy=%s", self.config_path)

    def stop(self) -> None:
        self._stop.set()
        self.voice.stop()
        self.audio.stop()
        if self._thread:
            self._thread.join(timeout=2)

    def reset(self) -> None:
        with self._machine_lock:
            self.machine.reset(self._context_from_status(self._last_detector_status or {}))
        self._record_event({"type": "state_machine_reset", "timestamp": time.time()})

    def set_manual_voice(self, enabled: bool) -> dict[str, Any]:
        """사용자가 먼저 말을 걸 수 있도록 상태머신과 별개로 음성 캡처를 제어한다.

        이후 Level 전이가 발생하면 정책의 voice_session 액션이 다시 우선 적용된다.
        """
        self.voice.set_enabled(enabled)
        self._record_event(
            {
                "type": "voice_manual",
                "enabled": enabled,
                "timestamp": time.time(),
            }
        )
        return self.voice.status()

    def reload_policy(self) -> None:
        """오디오/네트워크 연결은 유지하고 상태 정책만 디스크에서 다시 읽는다."""
        config = self._load_config()
        self.config = config
        self.poll_interval = float(config.get("runtime", {}).get("poll_interval_sec", 0.1))
        with self._machine_lock:
            self.machine = ConfigurableStateMachine(config["policy"], self.actions.execute)
            self.machine.start(self._context_from_status(self._last_detector_status or {}))
        self._record_event({"type": "policy_reloaded", "timestamp": time.time()})

    def complete_action(self, level: int, reason: str) -> None:
        for event in self.intervention_control.complete_action(
            level=level, reason=reason
        ):
            self._record_event(event)

    def start_action(
        self,
        *,
        level: int,
        warning_event_id: int,
        generation_id: int | None,
        management_session_id: int | None = None,
        required_action: str | None = None,
        intervention_index: int | None = None,
    ) -> None:
        for event in self.intervention_control.start_action(
            level=level,
            warning_event_id=warning_event_id,
            generation_id=generation_id,
            management_session_id=management_session_id,
            required_action=required_action,
            intervention_index=intervention_index,
        ):
            self._record_event(event)

    def queue_action(
        self,
        *,
        level: int,
        warning_event_id: int,
        generation_id: int | None,
        management_session_id: int | None = None,
        required_action: str | None = None,
        intervention_index: int | None = None,
    ) -> None:
        for event in self.intervention_control.queue_action(
            level=level,
            warning_event_id=warning_event_id,
            generation_id=generation_id,
            management_session_id=management_session_id,
            required_action=required_action,
            intervention_index=intervention_index,
        ):
            self._record_event(event)

    def reset_intervention(self, reason: str) -> None:
        """Clear model evidence and actions when a new driver session starts."""
        with self._machine_lock:
            self.intervention_control = InterventionControl(
                self.config.get("intervention_control", {}),
                rest_area_provider=self.rest_area_provider,
            )
            self.machine.reset({"risk_level": 0, "model_level": 0})
            self._last_detector_status = None
            self._last_machine_snapshot = self.machine.snapshot()
        with self._conversation_activity_lock:
            self._conversation_activity_until = float("-inf")
            self._conversation_activity_last_event = None
        self._record_event(
            {
                "type": "intervention_reset",
                "reason": reason,
                "timestamp": time.time(),
            }
        )

    def snapshot(self) -> dict[str, Any]:
        with self._events_lock:
            events = list(self._events)
        with self._machine_lock:
            intervention = deepcopy(self._last_machine_snapshot) or self.machine.snapshot()
        return {
            "intervention": intervention,
            "control": self.intervention_control.snapshot(),
            "detector": deepcopy(self._last_detector_status),
            "event_log_path": (
                str(self._event_log_path)
                if self._event_log_path is not None
                else None
            ),
            "voice": self.voice.status(),
            "audio_available": self.audio.available,
            "recent_events": events[-20:],
            "performance": self._performance_snapshot(),
            "conversation_escalation_guard": self._conversation_guard_snapshot(),
        }

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                raw_status = self.status_provider()
                if raw_status:
                    raw_status = deepcopy(raw_status)
                    raw_status.update(self._conversation_guard_snapshot())
                    self._last_detector_status = deepcopy(raw_status)
                    accepted_level, control_events = self.intervention_control.update(
                        raw_status
                    )
                    for event in control_events:
                        self._record_event(event)
                    control_snapshot = self.intervention_control.snapshot()
                    context = self._context_from_status(
                        raw_status,
                        accepted_level=accepted_level,
                        management_active=bool(
                            control_snapshot.get("management_active", False)
                        ),
                    )
                    update_started_ns = time.monotonic_ns()
                    with self._machine_lock:
                        previous_state = self.machine.state
                        self._last_machine_snapshot = self.machine.update(context)
                        current_state = self.machine.state
                    update_finished_ns = time.monotonic_ns()
                    self._record_latency(
                        "state_machine_update",
                        (update_finished_ns - update_started_ns) / 1_000_000.0,
                    )
                    decision_ns = raw_status.get("_decision_monotonic_ns")
                    if (
                        isinstance(decision_ns, int)
                        and decision_ns != self._last_measured_decision_ns
                        and decision_ns <= update_finished_ns
                    ):
                        self._record_latency(
                            "decision_to_state",
                            (update_finished_ns - decision_ns) / 1_000_000.0,
                        )
                        self._last_measured_decision_ns = decision_ns
                    if current_state != previous_state:
                        self._record_event(
                            {
                                "type": "state_transition",
                                "from": previous_state,
                                "to": current_state,
                                "risk_level": context["risk_level"],
                                "timestamp": time.time(),
                            }
                        )
            except Exception:
                logger.exception("Orin supervisor 주기 처리 실패")
            self._stop.wait(self.poll_interval)

    def _context_from_status(
        self,
        status: dict[str, Any],
        *,
        accepted_level: int | None = None,
        management_active: bool | None = None,
    ) -> dict[str, Any]:
        if management_active is None:
            management_active = bool(
                self.intervention_control.snapshot().get(
                    "management_active", False
                )
            )
        return {
            "risk_level": (
                int(accepted_level)
                if accepted_level is not None
                else int(status.get("escalation_level", 0))
            ),
            "model_level": int(status.get("escalation_level", 0)),
            "management_active": bool(management_active),
            "drowsy": bool(status.get("drowsy", False)),
            "face_found": bool(status.get("face_found", False)),
            "is_driving": bool(status.get("is_driving", False)),
            "speed_kmh": float(status.get("speed_kmh", 0.0)),
            "reasons": list(status.get("reasons", [])),
            "detector_timestamp": status.get("timestamp"),
        }

    def _record_event(self, event: dict[str, Any]) -> dict[str, Any]:
        with self._events_lock:
            self._event_sequence += 1
            enriched = deepcopy(event)
            enriched.setdefault("event_id", self._event_sequence)
            enriched.setdefault("_monotonic_ns", time.monotonic_ns())
            self._events.append(enriched)
            subscribers = tuple(self._event_subscribers)
        for subscriber in subscribers:
            try:
                subscriber(deepcopy(enriched))
            except Exception:
                logger.exception("Orin event subscriber failed")
        logger.info("Orin event: %s", enriched)
        self._append_event_log(enriched)
        return deepcopy(enriched)

    def _append_event_log(self, event: dict[str, Any]) -> None:
        if self._event_log_path is None:
            return
        try:
            import json

            self._event_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._event_log_lock, self._event_log_path.open(
                "a", encoding="utf-8"
            ) as output:
                output.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError:
            logger.exception("개입 이벤트 로그 기록 실패")

    def subscribe_events(
        self,
        subscriber: Callable[[dict[str, Any]], None],
    ) -> Callable[[], None]:
        """Subscribe to newly recorded events and return an unsubscribe callback."""
        with self._events_lock:
            self._event_subscribers.add(subscriber)

        def unsubscribe() -> None:
            with self._events_lock:
                self._event_subscribers.discard(subscriber)

        return unsubscribe

    def record_external_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """Record an event produced by a sibling service such as edge2server."""
        self._note_conversation_activity(event)
        control_events = self._management_interaction_events(event)
        recorded = self._record_event(event)
        for control_event in control_events:
            self._record_event(control_event)
        return recorded

    def _management_interaction_events(
        self, event: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Align management windows to actual user/phone playback boundaries."""
        event_type = str(event.get("type") or "")
        interaction_id = str(
            event.get("utterance_id")
            or event.get("audio_event_id")
            or event.get("stream_id")
            or ""
        ) or None
        kind = str(event.get("kind") or "")
        with self._machine_lock:
            if event_type == "voice_recording_started":
                return self.intervention_control.user_speech_started(
                    interaction_id
                )
            if event_type == "voice_utterance_captured":
                return self.intervention_control.user_speech_ended(
                    interaction_id
                )
            if event_type in {
                "phone_pcm_play_started",
                "phone_audio_started",
            } and kind == "voice_reply":
                return self.intervention_control.assistant_playback_started(
                    interaction_id
                )
            if event_type in {
                "phone_pcm_play_ended",
                "phone_audio_ended",
            } and kind == "voice_reply":
                return self.intervention_control.assistant_playback_ended(
                    interaction_id,
                    interrupted=bool(event.get("interrupted", False)),
                )
        return []

    def _note_conversation_activity(self, event: dict[str, Any]) -> None:
        """Keep a short, evidence-based dialogue guard for level escalation.

        Merely opening a LISTEN window does not qualify: it may be silence or
        warning-speaker leakage.  A detected utterance, STT/LLM progress or a
        phone reply does.  The guard expires on its own, so a user who starts
        a conversation then goes silent cannot suppress safety escalation.
        """
        event_type = str(event.get("type") or "")
        text = str(event.get("text") or event.get("llm_text") or "").strip()
        active = event_type in {
            "voice_recording_started",
            "voice_soft_endpoint_cancelled",
            "voice_pcm_reply_started",
        }
        if event_type in {"stt_partial", "stt_final", "llm_result"}:
            active = bool(text)
        elif event_type == "phone_audio_started":
            active = str(event.get("kind") or "") == "voice_reply"
        if not active:
            return
        now = time.monotonic()
        with self._conversation_activity_lock:
            self._conversation_activity_until = max(
                self._conversation_activity_until,
                now + self._conversation_activity_hold_sec,
            )
            self._conversation_activity_last_event = event_type

    def _conversation_guard_snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._conversation_activity_lock:
            remaining = max(0.0, self._conversation_activity_until - now)
            last_event = self._conversation_activity_last_event
        return {
            "conversation_active": remaining > 0.0,
            "conversation_activity_remaining_sec": round(remaining, 3),
            "conversation_activity_last_event": last_event,
        }

    def record_phone_ack(self, event_id: int, kind: str = "received") -> bool:
        with self._events_lock:
            event = next(
                (item for item in reversed(self._events) if item.get("event_id") == event_id),
                None,
            )
        if event is None:
            return False
        event_ns = event.get("_monotonic_ns")
        if not isinstance(event_ns, int):
            return False
        latency_ms = (time.monotonic_ns() - event_ns) / 1_000_000.0
        metric = "event_to_audio_schedule" if kind == "audio_scheduled" else "event_to_phone_ack"
        self._record_latency(metric, latency_ms)
        return True

    def _record_latency(self, name: str, value_ms: float) -> None:
        with self._performance_lock:
            self._latency_samples.setdefault(name, deque(maxlen=900)).append(float(value_ms))

    def _performance_snapshot(self) -> dict[str, Any]:
        with self._performance_lock:
            copied = {name: list(values) for name, values in self._latency_samples.items()}
        result: dict[str, Any] = {}
        for name, values in copied.items():
            if not values:
                continue
            array = np.asarray(values, dtype=np.float64)
            result[name] = {
                "count": int(array.size),
                "mean_ms": round(float(array.mean()), 3),
                "p50_ms": round(float(np.percentile(array, 50)), 3),
                "p95_ms": round(float(np.percentile(array, 95)), 3),
                "p99_ms": round(float(np.percentile(array, 99)), 3),
                "max_ms": round(float(array.max()), 3),
            }
        return result
