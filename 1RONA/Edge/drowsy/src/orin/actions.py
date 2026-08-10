from __future__ import annotations

"""상태머신 액션 이름을 실제 Orin 기능에 연결한다."""

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from .audio import AudioOutput
from .voice_bridge import VoiceBridge

logger = logging.getLogger(__name__)


class ActionRegistry:
    def __init__(
        self,
        audio_output: AudioOutput,
        voice_bridge: VoiceBridge,
        event_sink: Callable[[dict[str, Any]], None],
    ):
        self.audio_output = audio_output
        self.voice_bridge = voice_bridge
        self.event_sink = event_sink
        self._custom: dict[str, Callable[[dict[str, Any], str, dict[str, Any]], None]] = {}
        self._voice_command_generation = 0
        self._lock = threading.Lock()

    def register(
        self,
        name: str,
        handler: Callable[[dict[str, Any], str, dict[str, Any]], None],
    ) -> None:
        """추후 GPIO, CAN, EC2 조회 같은 액션을 코드 변경 최소화로 추가한다."""
        self._custom[name] = handler

    def execute(self, spec: dict[str, Any], state: str, context: dict[str, Any]) -> None:
        name = spec.get("action")
        if not name:
            logger.warning("action 키가 없는 액션을 무시합니다: %s", spec)
            return
        if name == "log":
            logger.info("[%s] %s", state, spec.get("message", ""))
        elif name == "emit_event":
            self.event_sink(
                {
                    "type": spec.get("event", "state_action"),
                    "state": state,
                    "risk_level": context.get("risk_level", 0),
                    "timestamp": time.time(),
                    "payload": spec.get("payload", {}),
                }
            )
        elif name == "local_alert":
            self.audio_output.play_alert(str(spec.get("alert_id", "urgent")))
            self.event_sink(
                {
                    "type": "local_alert",
                    "alert_id": spec.get("alert_id", "urgent"),
                    "state": state,
                    "timestamp": time.time(),
                }
            )
        elif name == "voice_session":
            enabled = bool(spec.get("enabled", True))
            delay_sec = float(spec.get("delay_sec", 0.0))
            self._set_voice_enabled(enabled, delay_sec)
            self.event_sink(
                {
                    "type": "voice_session",
                    "enabled": enabled,
                    "delay_sec": delay_sec,
                    "state": state,
                    "timestamp": time.time(),
                }
            )
        elif name in self._custom:
            self._custom[name](spec, state, context)
        else:
            logger.warning("등록되지 않은 액션을 무시합니다: %s", name)

    def _set_voice_enabled(self, enabled: bool, delay_sec: float) -> None:
        with self._lock:
            self._voice_command_generation += 1
            generation = self._voice_command_generation

        def apply() -> None:
            with self._lock:
                if generation != self._voice_command_generation:
                    return
            self.voice_bridge.set_enabled(enabled)

        if delay_sec > 0:
            threading.Timer(delay_sec, apply).start()
        else:
            apply()
