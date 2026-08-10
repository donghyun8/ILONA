from __future__ import annotations

"""PhonePcmStreamHub -> Pico(인형 스피커) 스트리밍 배선.

서버는 TTS가 만드는 대로 PCM을 Orin으로 밀어넣고(`/api/orin/reply/pcm/*`),
PhonePcmStreamHub가 그것을 `start`/`chunk`/`end`/`cancel`로 구독자에게 뿌린다.
`/ws/audio-stream`이 그 구독자 중 하나이고, 이 모듈이 두 번째 구독자다. 같은
청크를 같은 시점에 받으므로 출력 스트리밍으로 벌어둔 첫 재생 0.9초 단축이
(docs/27 4절) 인형 스피커에서도 유지된다.

`PicoAudioClient.play_wav()`를 쓰면 안 된다. 그건 완성된 파일을 요구하므로
TTS 합성이 끝날 때까지 기다리게 되고 그 0.9초를 반납한다.

허브는 HTTP 핸들러 스레드에서 구독자를 동기 호출한다. Pico 쓰기는 I2S 실시간
속도(32KB/s)로 역압을 받아 클립 길이만큼 블록하므로, 구독자에서 직접 쓰면 서버의
PCM POST가 그만큼 막힌다. 그래서 폰 경로와 같은 모양으로 큐 + 전용 writer
스레드를 둔다. `on_stream_event`는 큐에 넣기만 하고 절대 블록하지 않는다.
"""

import queue
import threading
import time
from typing import Any, Callable

from src.orin.pico_audio import (
    DEFAULT_SAMPLE_RATE,
    PicoStreamSession,
    led_mode_for_kind,
)

# 큐 1칸 = 청크 1개. 서버 청크가 대략 32ms 분량이므로 512칸은 약 16초.
# 이보다 밀리면 이미 실시간을 놓친 것이라 버리고 취소하는 게 맞다.
DEFAULT_QUEUE_MAXSIZE = 512

# 청크가 이만큼 안 오면 서버가 죽었거나 스트림이 유실된 것으로 보고 정리한다.
# 잠금을 잡은 채 방치하면 테스트 재생과 다음 스트림까지 막힌다.
DEFAULT_STALE_STREAM_SEC = 15.0


class PicoStreamSink:
    """허브 이벤트를 Pico 스트리밍 재생으로 옮긴다."""

    def __init__(
        self,
        client: Any,
        *,
        enabled: bool = False,
        mute_phone: bool = True,
        target_rate: int = DEFAULT_SAMPLE_RATE,
        queue_maxsize: int = DEFAULT_QUEUE_MAXSIZE,
        stale_stream_sec: float = DEFAULT_STALE_STREAM_SEC,
        event_sink: Callable[[dict[str, Any]], Any] | None = None,
        # 재생 경계를 상태머신으로 흘려보낸다. 폰이 음소거된 동안에는 폰이
        # `audio_started`/`audio_ended`를 낼 수 없으므로 인형이 그 역할을 한다.
        on_playback_event: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.client = client
        self.enabled = bool(enabled)
        # 폰과 인형이 동시에 같은 문장을 내면 서로 조금 엇갈려 겹쳐 들린다.
        # 인형으로 옮기는 것이 목적이므로 기본은 폰 오디오를 죽인다.
        self.mute_phone = bool(mute_phone)
        self.target_rate = int(target_rate)
        self.stale_stream_sec = float(stale_stream_sec)
        self.event_sink = event_sink
        self.on_playback_event = on_playback_event
        self.clock = clock

        self._queue: queue.Queue[tuple[str, dict[str, Any], bytes | None]] = (
            queue.Queue(maxsize=max(8, int(queue_maxsize)))
        )
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

        self._active_stream_id: str | None = None
        self._active_metadata: dict[str, Any] | None = None
        self._session: PicoStreamSession | None = None
        self._ratecv_state: Any = None
        self._source_rate: int = 0
        self._last_chunk_at: float | None = None
        self._blocked_streams: set[str] = set()

        self.streams_played = 0
        self.streams_failed = 0
        self.wavs_played = 0
        self.wavs_failed = 0
        self.dropped_chunks = 0
        self.last_error: str | None = None
        self.last_result: dict[str, Any] | None = None

    # ---- 수명 ---------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        thread = threading.Thread(
            target=self._run, name="pico-stream-writer", daemon=True
        )
        self._thread = thread
        thread.start()

    def close(self, timeout: float = 3.0) -> None:
        self._stop.set()
        try:
            self._queue.put_nowait(("__shutdown__", {}, None))
        except queue.Full:
            pass
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=timeout)

    # ---- 허브 구독자 --------------------------------------------------------

    def on_stream_event(
        self, kind: str, metadata: dict[str, Any], pcm: bytes | None
    ) -> None:
        """PhonePcmStreamHub.subscribe()에 그대로 넘긴다. 블록하지 않는다."""
        if not self.enabled:
            return
        stream_id = str(metadata.get("stream_id", ""))

        if kind == "start":
            self._blocked_streams.discard(stream_id)
        elif stream_id in self._blocked_streams and kind != "cancel":
            return

        try:
            self._queue.put_nowait((kind, metadata, pcm))
        except queue.Full:
            # 실시간을 놓친 스트림이다. 조각조각 이어 붙이면 끊긴 소리가 나므로
            # 스트림 전체를 포기하고 다음 문장을 기다린다.
            self.dropped_chunks += 1
            self._blocked_streams.add(stream_id)
            self._emit(
                {
                    "type": "pico_stream_queue_overflow",
                    "stream_id": stream_id,
                    "queue_size": self._queue.maxsize,
                }
            )
            try:
                self._queue.put_nowait(("cancel", dict(metadata), None))
            except queue.Full:
                pass

    def cancel_active(self, reason: str) -> None:
        """진행 중인 스트림을 정리한다. `enabled`와 무관하게 동작한다.

        토글로 끄는 순간에도 직렬 잠금을 반납해야 하므로 `on_stream_event`의
        enabled 검사를 우회하는 별도 경로가 필요하다.
        """
        try:
            self._queue.put_nowait(
                ("cancel", {"stream_id": self._active_stream_id or "", "reason": reason}, None)
            )
        except queue.Full:
            pass

    def play_wav_async(
        self,
        wav_bytes: bytes,
        *,
        on_started: Callable[[], Any] | None = None,
        on_done: Callable[[], Any] | None = None,
        label: str = "",
    ) -> bool:
        """캐시 WAV(경고 폴백)를 writer 스레드에 맡긴다. 블록하지 않는다.

        스트리밍과 같은 큐를 쓰므로 직렬 포트 경합이 생기지 않는다. 호출자가
        상태머신 스레드일 수 있어서 여기서 절대 기다리지 않는다.
        """
        if not self.enabled:
            return False
        try:
            self._queue.put_nowait(
                (
                    "wav",
                    {
                        "on_started": on_started,
                        "on_done": on_done,
                        "label": label,
                    },
                    wav_bytes,
                )
            )
        except queue.Full:
            self._emit(
                {
                    "type": "pico_wav_dropped",
                    "label": label,
                    "reason": "writer_queue_full",
                }
            )
            return False
        return True

    def available(self) -> bool:
        """지금 인형으로 소리를 낼 수 있는가."""
        if not self.enabled:
            return False
        try:
            status = self.client.status()
        except Exception:
            return False
        if status.get("connected"):
            return True
        # 아직 연결 전이면 장치가 있고 쓸 수 있는지로 판단한다. 첫 재생에서
        # 열게 되므로 연결 여부만 보면 항상 불가로 나온다.
        if status.get("permission_blocked"):
            return False
        resolved = status.get("resolved")
        if not resolved:
            return False
        for candidate in status.get("candidates") or ():
            if candidate.get("path") == resolved:
                return bool(candidate.get("writable"))
        return False

    def owns_playback(self) -> bool:
        """인형이 재생을 독점하고 있는가.

        폰 음소거가 켜져 있으면 폰은 소리를 내지 않으니 재생 경계 신호도 낼 수
        없다. 그때만 인형이 그 역할을 대신한다. 둘 다 내면 개입이 두 번 확정된다.
        """
        return bool(self.enabled and self.mute_phone)

    def should_forward_to_phone(self, kind: str) -> bool:
        """`/ws/audio-stream`이 이 청크를 폰으로 보낼지 물어본다.

        `start`/`end`/`cancel`은 항상 보낸다 - 폰 UI가 재생 상태를 그걸로
        표시하기 때문이다. 소리가 되는 `chunk`만 막는다.
        """
        if not (self.enabled and self.mute_phone):
            return True
        return kind != "chunk"

    # ---- writer 스레드 ------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                self._expire_stale_stream()
                continue
            kind, metadata, pcm = item
            if kind == "__shutdown__":
                break
            try:
                self._handle(kind, metadata, pcm)
            except Exception as exc:  # writer 스레드는 절대 죽지 않는다
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._emit(
                    {
                        "type": "pico_stream_error",
                        "kind": kind,
                        "reason": self.last_error,
                    }
                )
                self._abort("writer_exception")
        self._abort("shutdown")

    def _handle(
        self, kind: str, metadata: dict[str, Any], pcm: bytes | None
    ) -> None:
        stream_id = str(metadata.get("stream_id", ""))

        if kind == "wav":
            self._play_wav(metadata, pcm or b"")
            return
        if kind == "start":
            self._begin(stream_id, metadata)
            return
        if kind == "cancel":
            if self._active_stream_id in (None, stream_id):
                self._abort(str(metadata.get("reason", "cancelled")))
            return
        if stream_id != self._active_stream_id:
            # 시작을 놓친 스트림의 꼬리다. 방금 취소한 스트림에서 흔히 온다.
            return
        if kind == "chunk":
            self._feed(pcm or b"")
            return
        if kind == "end":
            self._end(metadata)

    def _play_wav(self, metadata: dict[str, Any], wav_bytes: bytes) -> None:
        label = str(metadata.get("label") or "")
        # 경고는 대화를 끊고 들어온다. 진행 중 스트림을 먼저 정리해야 직렬 잠금이
        # 풀리고 play_wav가 잠금을 잡을 수 있다.
        if self._active_stream_id is not None:
            self._abort("preempted_by_warning")

        # 재생 시작을 먼저 알린다. play_wav는 클립이 끝날 때까지 돌아오지 않으므로
        # 여기서 알리지 않으면 개입 시작 기록이 재생 종료와 같은 시점으로 밀린다.
        # STARTED ack까지 실측 3.5ms라 오차는 무시할 수 있다.
        on_started = metadata.get("on_started")
        if callable(on_started):
            try:
                on_started()
            except Exception as exc:
                self.last_error = f"on_started_failed: {exc}"

        result = None
        try:
            result = self.client.play_wav(
                wav_bytes, led_mode=led_mode_for_kind(label)
            )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
        ok = bool(getattr(result, "ok", False))
        if ok:
            self.wavs_played += 1
        else:
            self.wavs_failed += 1
            self.last_error = getattr(result, "reason", None) or self.last_error
        event = (
            result.as_event(label=label)
            if result is not None
            else {"ok": False, "reason": self.last_error, "label": label}
        )
        self.last_result = event
        self._emit({"type": "pico_wav_finished", **event})

        # 성공이든 실패든 완료를 알린다. 알리지 않으면 경고 사다리가 이 개입에
        # 걸린 채 멈춘다. 실패 시에도 duration 타이머가 있지만 그건 최후 수단이다.
        on_done = metadata.get("on_done")
        if callable(on_done):
            try:
                on_done()
            except Exception as exc:
                self.last_error = f"on_done_failed: {exc}"

    def _begin(self, stream_id: str, metadata: dict[str, Any]) -> None:
        if self._active_stream_id is not None:
            # 서버가 앞 문장을 끝내지 않고 새 문장을 시작했다. 경고가 대화를
            # 선점하는 경우가 이렇게 온다.
            self._abort("preempted_by_new_stream")

        source_rate = int(metadata.get("sample_rate", 0)) or self.target_rate
        self._source_rate = source_rate
        self._ratecv_state = None
        self._last_chunk_at = self.clock()

        session = self.client.begin_stream(
            sample_rate=self.target_rate,
            channels=1,
            bits_per_sample=16,
            stream_id=stream_id,
            led_mode=led_mode_for_kind(str(metadata.get("kind") or "")),
        )
        self._session = session
        if not getattr(session, "ok", False):
            self.streams_failed += 1
            self.last_error = getattr(session, "reason", None)
            self._session = None
            self._blocked_streams.add(stream_id)
            self._emit(
                {
                    "type": "pico_stream_start_failed",
                    "stream_id": stream_id,
                    "reason": self.last_error,
                }
            )
            return

        self._active_stream_id = stream_id
        self._active_metadata = dict(metadata)
        self._notify_playback("started", metadata)
        self._emit(
            {
                "type": "pico_stream_started",
                "stream_id": stream_id,
                "source_sample_rate": source_rate,
                "target_sample_rate": self.target_rate,
                "utterance_id": metadata.get("utterance_id"),
            }
        )

    def _feed(self, pcm: bytes) -> None:
        if not pcm or self._session is None:
            return
        self._last_chunk_at = self.clock()
        payload = self._resample(pcm)
        if not self.client.feed_stream(payload):
            self.streams_failed += 1
            self.last_error = getattr(self.client, "last_error", None)
            self._emit(
                {
                    "type": "pico_stream_feed_failed",
                    "stream_id": self._active_stream_id,
                    "reason": self.last_error,
                }
            )
            self._reset_stream()

    def _end(self, metadata: dict[str, Any]) -> None:
        session = self.client.end_stream(wait_for_play_done=True)
        stream_id = self._active_stream_id
        self._reset_stream()
        self._notify_playback("ended", metadata, interrupted=False)
        if session is None:
            return
        ok = bool(getattr(session, "ok", False)) and not getattr(
            session, "reason", None
        )
        if ok:
            self.streams_played += 1
        else:
            self.streams_failed += 1
            self.last_error = getattr(session, "reason", None)
        self.last_result = session.as_event(
            utterance_id=metadata.get("utterance_id")
        )
        self._emit({"type": "pico_stream_finished", **self.last_result})

    def _abort(self, reason: str) -> None:
        if self._session is None and self._active_stream_id is None:
            return
        stream_id = self._active_stream_id
        aborted_metadata = self._active_metadata
        try:
            self.client.abort_stream(reason)
        finally:
            self._reset_stream()
        if aborted_metadata is not None:
            # 중단을 알리지 않으면 개입이 확정되지 않은 채 남는다.
            self._notify_playback("ended", aborted_metadata, interrupted=True)
        self._emit(
            {
                "type": "pico_stream_aborted",
                "stream_id": stream_id,
                "reason": reason,
            }
        )

    def _notify_playback(
        self, phase: str, metadata: dict[str, Any], *, interrupted: bool = False
    ) -> None:
        if self.on_playback_event is None or not self.owns_playback():
            return
        try:
            self.on_playback_event(phase, metadata, interrupted=interrupted)
        except Exception as exc:
            self.last_error = f"playback_notify_failed: {exc}"

    def _reset_stream(self) -> None:
        self._active_stream_id = None
        self._active_metadata = None
        self._session = None
        self._ratecv_state = None
        self._last_chunk_at = None

    def _expire_stale_stream(self) -> None:
        if self._active_stream_id is None or self._last_chunk_at is None:
            return
        if self.clock() - self._last_chunk_at < self.stale_stream_sec:
            return
        # 잠금을 잡은 채 방치하면 다음 스트림과 /pico/test까지 막힌다.
        self._abort("stream_stalled")

    def _resample(self, pcm: bytes) -> bytes:
        if self._source_rate == self.target_rate:
            return pcm
        import audioop

        # ratecv 상태를 청크 사이에 이어야 한다. 청크마다 새로 시작하면 경계마다
        # 위상이 끊겨 딸깍거린다.
        converted, self._ratecv_state = audioop.ratecv(
            pcm, 2, 1, self._source_rate, self.target_rate, self._ratecv_state
        )
        return converted

    # ---- 상태 ---------------------------------------------------------------

    def _emit(self, event: dict[str, Any]) -> None:
        if self.event_sink is None:
            return
        payload = {"timestamp": time.time(), **event}
        try:
            self.event_sink(payload)
        except Exception:
            pass

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "mute_phone": self.mute_phone,
            "target_sample_rate": self.target_rate,
            "writer_alive": bool(
                self._thread is not None and self._thread.is_alive()
            ),
            "active_stream_id": self._active_stream_id,
            "queued": self._queue.qsize(),
            "queue_maxsize": self._queue.maxsize,
            "streams_played": self.streams_played,
            "streams_failed": self.streams_failed,
            "wavs_played": self.wavs_played,
            "wavs_failed": self.wavs_failed,
            "dropped_chunks": self.dropped_chunks,
            "last_error": self.last_error,
            "last_result": self.last_result,
        }
