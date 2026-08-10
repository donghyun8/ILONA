from __future__ import annotations

"""경고 폴백 WAV의 출력 대상을 고른다: 인형 스피커 또는 폰.

`LevelAlertCoordinator`는 캐시된 `level1/2/3.wav`를 `PhoneAudioHub`로 내보낸다.
서버 TTS는 `PhonePcmStreamHub`를 타서 이미 인형으로 넘어갔지만 이 폴백만 폰에
남아 있었다. 폰을 빼면 서버가 늦을 때 소리가 아예 없어진다 - 폰이 안 붙어 있으면
`phone_audio_unavailable`로 건너뛰기 때문이다.

`LevelAlertCoordinator`가 실제로 쓰는 것은 `.status()`와 `.publish()` 둘뿐이다.
그래서 상태머신을 건드리지 않고 그 두 개만 흉내내는 라우터를 끼운다. 경고 사다리의
타이밍 소유권도 그대로 유지된다:

    폰   : 폰이 `audio_ended`를 보고 -> level_alert.audio_ended(event_id)
    인형 : Pico가 `PLAY_DONE`을 보고 -> 같은 level_alert.audio_ended(event_id)

둘 다 실패하면 기존 `duration_fallback` 타이머가 최후 수단으로 남는다.
"""

import time
from typing import Any, Callable


class WarningAudioRouter:
    """`PhoneAudioHub`의 publish/status 계약을 유지하면서 출력을 라우팅한다."""

    def __init__(
        self,
        phone_audio: Any,
        pico_sink: Any,
        *,
        on_pico_started: Callable[[int, str], Any] | None = None,
        on_pico_ended: Callable[[int, str], Any] | None = None,
        event_sink: Callable[[dict[str, Any]], Any] | None = None,
    ):
        self.phone_audio = phone_audio
        self.pico_sink = pico_sink
        self.on_pico_started = on_pico_started
        self.on_pico_ended = on_pico_ended
        self.event_sink = event_sink
        self._sequence = 0
        self.last_target: str | None = None
        self.pico_publishes = 0
        self.phone_publishes = 0

    # ---- 대상 선택 ----------------------------------------------------------

    def target(self) -> str:
        if self.pico_sink is not None and self.pico_sink.available():
            return "pico"
        return "phone"

    # ---- PhoneAudioHub 계약 -------------------------------------------------

    def status(self) -> dict[str, Any]:
        """`connected_clients`가 0이면 level_alert가 경고를 포기한다.

        인형이 준비돼 있으면 폰이 없어도 1을 보고해야 한다. 그게 폰을 빼는 것의
        핵심이다.
        """
        phone_status = dict(self.phone_audio.status())
        if self.target() == "pico":
            phone_clients = int(phone_status.get("connected_clients", 0))
            return {
                **phone_status,
                "connected_clients": 1,
                "target": "pico",
                "phone_connected_clients": phone_clients,
            }
        return {**phone_status, "target": "phone"}

    def publish(
        self,
        wav_bytes: bytes,
        *,
        event_id: int,
        kind: str = "voice_reply",
        priority: int = 0,
        interrupt: bool = False,
        **extra: Any,
    ) -> dict[str, Any]:
        if self.target() != "pico":
            self.phone_publishes += 1
            self.last_target = "phone"
            return self.phone_audio.publish(
                wav_bytes,
                event_id=event_id,
                kind=kind,
                priority=priority,
                interrupt=interrupt,
                **extra,
            )

        self._sequence += 1
        reply_id = self._sequence
        queued = self.pico_sink.play_wav_async(
            wav_bytes,
            on_started=self._make_started_callback(event_id, kind),
            on_done=self._make_done_callback(event_id, kind),
            label=kind,
        )
        self.pico_publishes += 1
        self.last_target = "pico"
        self._emit(
            {
                "type": "warning_audio_routed",
                "target": "pico",
                "event_id": event_id,
                "kind": kind,
                "queued": bool(queued),
                "bytes": len(wav_bytes),
            }
        )
        return {
            "type": "voice_audio",
            "reply_id": reply_id,
            "event_id": event_id,
            "kind": kind,
            "priority": int(priority),
            "interrupt": bool(interrupt),
            "bytes": len(wav_bytes),
            "target": "pico",
            # 인형은 구독자 개념이 없다. 큐에 들어갔으면 1대에 전달된 것으로 본다.
            "delivered_clients": 1 if queued else 0,
            "timestamp": time.time(),
        }

    # ---- 완료 통지 ----------------------------------------------------------

    def _make_started_callback(
        self, event_id: int, kind: str
    ) -> Callable[[], None]:
        def started() -> None:
            if self.on_pico_started is None:
                return
            self.on_pico_started(int(event_id), kind)

        return started

    def _make_done_callback(
        self, event_id: int, kind: str
    ) -> Callable[[], None]:
        def done() -> None:
            if self.on_pico_ended is None:
                return
            self.on_pico_ended(int(event_id), kind)

        return done

    def _emit(self, event: dict[str, Any]) -> None:
        if self.event_sink is None:
            return
        try:
            self.event_sink({"timestamp": time.time(), **event})
        except Exception:
            pass

    def router_status(self) -> dict[str, Any]:
        return {
            "target": self.target(),
            "last_target": self.last_target,
            "pico_publishes": self.pico_publishes,
            "phone_publishes": self.phone_publishes,
        }
