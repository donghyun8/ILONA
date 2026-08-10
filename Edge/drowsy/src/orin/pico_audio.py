from __future__ import annotations

"""Raspberry Pi Pico USB CDC 오디오 출력 (인형 내부 스피커).

    로컬 음성 서버 → Orin → USB CDC → Pico → I2S → MAX98357A → 스피커

이 모듈은 프레이밍과 전송만 담당한다. 졸음 상태머신은 여기에 의존하지 않는다 -
Pico 연결 실패가 안전 경고 로직 전체의 실패로 이어지면 안 되므로, 호출자는 반환된
결과를 보고 기존 휴대폰/로컬 출력으로 폴백한다.

바이너리 PCM과 텍스트 명령이 섞여 파싱이 깨지지 않도록 고정 길이 헤더를 쓴다.

    Magic       4 bytes   b"AUD0"
    Command     1 byte
    PayloadLen  4 bytes   big-endian uint32
    Payload     N bytes
"""

import os
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

MAGIC = b"AUD0"
HEADER_STRUCT = struct.Struct(">4sBI")
HEADER_SIZE = HEADER_STRUCT.size  # 9

# 0x80 이상을 쓴다. 0x01~0x06은 MicroPython REPL 제어문자와 정면으로 겹쳐서
# (0x01 Ctrl-A raw REPL, 0x02 Ctrl-B, 0x03 Ctrl-C 중단, 0x04 Ctrl-D 소프트 리부트)
# 펌웨어가 stdin을 잡기 전이나 main.py가 죽은 뒤에 스트림이 Pico를 반복 리셋한다.
# 실측에서 PING(0x01)이 "raw REPL; CTRL-B to exit"를 돌려주고 첫 청크도 못 나갔다.
CMD_PING = 0x81
CMD_PLAY_START = 0x82
CMD_PCM_CHUNK = 0x83
CMD_PLAY_END = 0x84
CMD_STOP = 0x85
CMD_SET_VOLUME = 0x86

# PLAY_START payload: sample_rate, channels, bits_per_sample, total_pcm_bytes,
# led_mode (2026-08-08 펌웨어 확장 - 13바이트). 펌웨어는 구 12바이트도 받으며
# 그때 led_mode 는 1(일반 대화)로 처리한다.
PLAY_START_STRUCT = struct.Struct(">IHHIB")
PLAY_START_STRUCT_LEGACY = struct.Struct(">IHHI")

# 인형 LED 모드. 값은 펌웨어 계약이다 (firmware/pico/main.py).
LED_MODE_OFF = 0      # 평상시
LED_MODE_NORMAL = 1   # 일반 대화 - 재생 중 고정 점등
LED_MODE_WARNING = 2  # 졸음 경고 - 재생 중 빠른 점멸


def led_mode_for_kind(kind: str | None) -> int:
    """재생 종류로 LED 모드를 정한다.

    사용자 규칙(2026-08-08): 경고 트리거와 4초 단위 개입은 **모두 경고**다.
    고정 점등은 일상 대화(voice_reply)뿐이다. 모르는 종류는 경고로 둔다 -
    경고가 차분하게 켜지는 것보다 대화가 깜빡이는 쪽이 덜 위험하다.
    """
    normalized = (kind or "").strip().lower()
    if normalized == "voice_reply":
        return LED_MODE_NORMAL
    return LED_MODE_WARNING

# 16kHz/16bit/mono에서 1024 bytes = 32ms. USB CDC 대역폭(약 32KB/s)에 여유가 크다.
DEFAULT_CHUNK_BYTES = 1024
DEFAULT_SAMPLE_RATE = 16000

# 재부팅·재연결로 ttyACM 번호가 바뀔 수 있어 udev 고정 경로를 먼저 본다.
DEVICE_CANDIDATES = ("/dev/pico_audio", "/dev/ttyACM0", "/dev/ttyACM1")

# MicroPython 보드로 인식되는 Pico의 USB 식별자.
PICO_VID_PID = ("2e8a", "0005")


class PicoAudioError(RuntimeError):
    pass


def frame(command: int, payload: bytes = b"") -> bytes:
    """고정 길이 헤더를 붙인 한 프레임을 만든다."""
    if len(payload) > 0xFFFFFFFF:
        raise ValueError("payload too large")
    return HEADER_STRUCT.pack(MAGIC, command, len(payload)) + payload


def play_start_payload(
    sample_rate: int,
    channels: int,
    bits_per_sample: int,
    total_pcm_bytes: int,
    led_mode: int = LED_MODE_NORMAL,
) -> bytes:
    return PLAY_START_STRUCT.pack(
        int(sample_rate),
        int(channels),
        int(bits_per_sample),
        int(total_pcm_bytes),
        int(led_mode) & 0xFF,
    )


def parse_play_start_payload(payload: bytes) -> dict[str, int]:
    # 13바이트(신형)와 12바이트(구형) 둘 다 읽는다 - 펌웨어와 같은 규칙.
    if len(payload) >= PLAY_START_STRUCT.size:
        rate, channels, bits, total, led_mode = PLAY_START_STRUCT.unpack(
            payload[: PLAY_START_STRUCT.size]
        )
    else:
        rate, channels, bits, total = PLAY_START_STRUCT_LEGACY.unpack(
            payload[: PLAY_START_STRUCT_LEGACY.size]
        )
        led_mode = LED_MODE_NORMAL
    return {
        "sample_rate": rate,
        "channels": channels,
        "bits_per_sample": bits,
        "total_pcm_bytes": total,
        "led_mode": led_mode,
    }


def resolve_device(
    candidates: tuple[str, ...] = DEVICE_CANDIDATES,
) -> str | None:
    """쓰기 가능한 첫 후보 경로를 돌려준다.

    존재하지만 권한이 없는 경우를 구분해서 알려주기 위해 os.access까지 본다 -
    orin 사용자가 dialout 그룹에 없으면 장치가 보이는데도 열 수 없다.
    """
    for path in candidates:
        if os.path.exists(path) and os.access(path, os.W_OK):
            return path
    return None


def device_diagnostic(
    candidates: tuple[str, ...] = DEVICE_CANDIDATES,
) -> dict[str, Any]:
    """왜 열 수 없는지 로그로 판별할 수 있게 상태를 모아준다."""
    entries = []
    for path in candidates:
        exists = os.path.exists(path)
        entries.append(
            {
                "path": path,
                "exists": exists,
                "writable": bool(exists and os.access(path, os.W_OK)),
            }
        )
    resolved = resolve_device(candidates)
    blocked = [e for e in entries if e["exists"] and not e["writable"]]
    return {
        "resolved": resolved,
        "candidates": entries,
        # 장치는 있는데 못 여는 상황을 명시적으로 표시한다.
        "permission_blocked": bool(resolved is None and blocked),
        "hint": (
            "sudo usermod -aG dialout $USER 후 재로그인, 또는 udev rule로 "
            "/dev/pico_audio 고정"
            if resolved is None and blocked
            else None
        ),
    }


def wav_to_pcm(
    wav_bytes: bytes, target_rate: int = DEFAULT_SAMPLE_RATE
) -> tuple[bytes, int]:
    """RIFF WAV을 mono s16le raw PCM으로 변환한다. (pcm, sample_rate) 반환.

    ffmpeg를 쓰지 않는다 - 이 Jetson에 설치돼 있지 않고, 표준 라이브러리
    audioop.ratecv로 32kHz→16kHz 변환이 충분히 처리된다. 경고 WAV와 서버 응답이
    모두 32kHz/mono/16bit이므로 다운샘플 한 단계만 필요하다.
    """
    import io
    import wave

    with wave.open(io.BytesIO(wav_bytes), "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        rate = source.getframerate()
        pcm = source.readframes(source.getnframes())
    return pcm_to_target(pcm, rate, channels, width, target_rate)


def pcm_to_target(
    pcm: bytes,
    sample_rate: int,
    channels: int,
    sample_width: int,
    target_rate: int = DEFAULT_SAMPLE_RATE,
) -> tuple[bytes, int]:
    """raw PCM을 mono / 16-bit / target_rate로 맞춘다."""
    import audioop

    if sample_width != 2:
        pcm = audioop.lin2lin(pcm, sample_width, 2)
        sample_width = 2
    if channels > 1:
        pcm = audioop.tomono(pcm, 2, 0.5, 0.5)
    if sample_rate != target_rate:
        pcm, _ = audioop.ratecv(pcm, 2, 1, sample_rate, target_rate, None)
    return pcm, target_rate


def _clamp_volume(volume: Any) -> float:
    """0.0~1.0으로 제한한다. 1.0을 넘기면 int16 범위를 벗어나 클리핑된다."""
    try:
        value = float(volume)
    except (TypeError, ValueError):
        return 1.0
    if value != value:  # NaN
        return 1.0
    return min(max(value, 0.0), 1.0)


def scale_pcm(pcm: bytes, volume: float) -> bytes:
    """s16le PCM의 진폭을 조절한다. 감쇠 전용이므로 클리핑이 없다.

    Jetson에서 미리 줄여 보내면 Pico 펌웨어는 손대지 않아도 되고, MAX98357A의
    GAIN 핀을 다시 배선할 필요도 없다.
    """
    if not pcm:
        return pcm
    volume = _clamp_volume(volume)
    if volume >= 1.0:
        return pcm
    if volume <= 0.0:
        return b"\x00" * len(pcm)
    import audioop

    # 홀수 바이트는 프레임이 깨진 것이다. 조용히 왜곡시키지 않고 그대로 넘긴다.
    if len(pcm) % 2:
        return pcm
    return audioop.mul(pcm, 2, volume)


@dataclass
class PicoStreamSession:
    """생성 중인 TTS를 흘려보내는 재생 1건. 총 길이를 미리 모른다."""

    sample_rate: int = DEFAULT_SAMPLE_RATE
    channels: int = 1
    bits_per_sample: int = 16
    stream_id: str = ""
    pcm_bytes: int = 0
    chunks_sent: int = 0
    dropped_bytes: int = 0
    ok: bool = False
    reason: str | None = None
    begun_at: float | None = None
    started_ack_at: float | None = None
    ended_at: float | None = None
    play_done_at: float | None = None
    acks: list[str] = field(default_factory=list)

    def as_event(self, **extra: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "reason": self.reason,
            "stream_id": self.stream_id,
            "sample_rate": self.sample_rate,
            "pcm_bytes": self.pcm_bytes,
            "chunks_sent": self.chunks_sent,
            "dropped_bytes": self.dropped_bytes,
            "acks": list(self.acks),
        }
        if self.begun_at is not None and self.started_ack_at is not None:
            # 체감 지연: PLAY_START -> STARTED. 전송 시간은 재생과 겹치므로
            # 지연이 아니다.
            payload["first_audio_ms"] = round(
                (self.started_ack_at - self.begun_at) * 1000, 3
            )
        if self.begun_at is not None and self.play_done_at is not None:
            payload["play_done_ms"] = round(
                (self.play_done_at - self.begun_at) * 1000, 3
            )
        payload.update(extra)
        return payload


@dataclass
class PicoPlaybackResult:
    ok: bool
    reason: str | None = None
    device: str | None = None
    pcm_bytes: int = 0
    sample_rate: int = DEFAULT_SAMPLE_RATE
    chunks_sent: int = 0
    send_started_at: float | None = None
    started_ack_at: float | None = None
    send_finished_at: float | None = None
    play_done_at: float | None = None
    acks: list[str] = field(default_factory=list)

    def as_event(self, **extra: Any) -> dict[str, Any]:
        payload = {
            "ok": self.ok,
            "reason": self.reason,
            "device": self.device,
            "pcm_bytes": self.pcm_bytes,
            "sample_rate": self.sample_rate,
            "chunks_sent": self.chunks_sent,
            "acks": list(self.acks),
        }
        if self.send_started_at and self.started_ack_at:
            # PLAY_START -> STARTED. 펌웨어가 I2S를 열고 응답한 시점이라
            # 운전자가 첫 소리를 듣기까지의 지연에 가장 가깝다. 뒤따르는
            # send_ms는 전송이 실시간 속도로 제한되는 시간이지 체감 지연이 아니다.
            payload["first_audio_ms"] = round(
                (self.started_ack_at - self.send_started_at) * 1000, 3
            )
        if self.send_started_at and self.send_finished_at:
            payload["send_ms"] = round(
                (self.send_finished_at - self.send_started_at) * 1000, 3
            )
        if self.send_started_at and self.play_done_at:
            payload["play_done_ms"] = round(
                (self.play_done_at - self.send_started_at) * 1000, 3
            )
        payload.update(extra)
        return payload


class PicoAudioClient:
    """USB CDC로 Pico에 PCM을 보내는 단일 창구.

    상태머신이나 TTS 코드가 직접 시리얼 포트에 쓰지 않고 이 클래스만 거치게 해서,
    여러 스레드가 동시에 /dev/ttyACM*에 쓰는 상황을 막는다.
    """

    def __init__(
        self,
        device: str | None = None,
        *,
        baudrate: int = 115200,
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
        connect_timeout_sec: float = 1.0,
        # 펌웨어는 부팅 직후 Thonny로 Ctrl-C를 걸 수 있는 정비 창을 5초 둔다. 그
        # 창 동안은 kbd_intr가 아직 살아 있어서 PCM 안의 0x04(Ctrl-D)가 보드를
        # 소프트 리부트시킨다 - 실측에서 배너가 ack으로 잡히고 2청크에서 끊겼다.
        # 그래서 PCM은 READY를 받은 뒤에만 보낸다. PING 프레임 자체에는 제어문자가
        # 없어 창 중에 보내도 안전하다.
        ready_timeout_sec: float = 8.0,
        start_ack_timeout_sec: float = 1.0,
        play_done_grace_sec: float = 2.0,
        # 스트리밍은 총 길이를 모르니 write 타임아웃을 클립 길이로 못 잡는다.
        # 최악은 ibuf(40000B = 1.25초)가 꽉 찬 상태의 역압이므로 그 이상을 준다.
        stream_write_timeout_sec: float = 5.0,
        stream_play_done_timeout_sec: float = 5.0,
        stream_lock_timeout_sec: float = 2.0,
        # 출력 음량. 1.0이 원본, 0.7이 약 -3.1dB.
        # 감쇠만 허용한다 - 증폭은 int16을 넘겨 클리핑되므로 하드웨어 GAIN 핀
        # (미연결 9dB / GND 12dB)으로 올리는 것이 맞다.
        volume: float = 1.0,
        serial_factory: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Any] = time.sleep,
        event_sink: Callable[[dict[str, Any]], Any] | None = None,
    ):
        self.configured_device = device
        self.baudrate = baudrate
        self.chunk_bytes = max(64, int(chunk_bytes))
        self.connect_timeout_sec = connect_timeout_sec
        self.ready_timeout_sec = ready_timeout_sec
        self.start_ack_timeout_sec = start_ack_timeout_sec
        self.play_done_grace_sec = play_done_grace_sec
        self.stream_write_timeout_sec = stream_write_timeout_sec
        self.stream_play_done_timeout_sec = stream_play_done_timeout_sec
        self.stream_lock_timeout_sec = stream_lock_timeout_sec
        self.volume = _clamp_volume(volume)
        self._serial_factory = serial_factory
        self.clock = clock
        self.sleep = sleep
        self.event_sink = event_sink

        self._lock = threading.Lock()
        self._serial: Any = None
        self.device: str | None = None
        self.state = "IDLE"
        self.reconnect_count = 0
        self.last_error: str | None = None
        self.ready_ack = False
        self._stop_requested = False
        self._stream: PicoStreamSession | None = None
        self._stream_lock_held = False

    # ---- 연결 ---------------------------------------------------------------

    def _open_serial(self, path: str) -> Any:
        if self._serial_factory is not None:
            return self._serial_factory(
                path, self.baudrate, self.connect_timeout_sec
            )
        import serial  # pyserial. 없으면 호출자가 폴백한다.

        return serial.Serial(
            path,
            self.baudrate,
            timeout=self.connect_timeout_sec,
            write_timeout=self.connect_timeout_sec,
        )

    def connect(self) -> bool:
        """포트를 열고 PING으로 응답을 확인한다. 실패해도 예외를 던지지 않는다."""
        if self._serial is not None:
            return True
        path = self.configured_device or resolve_device()
        if path is None:
            self.last_error = "device_unavailable"
            self.state = "ERROR"
            return False
        try:
            self._serial = self._open_serial(path)
            self.device = path
        except Exception as exc:
            self._serial = None
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.state = "ERROR"
            return False

        ready, acks = self._wait_for_ready()
        self.state = "IDLE"
        self.last_error = None
        self.ready_ack = ready
        self._emit(
            {
                "type": "pico_audio_connected",
                "device": path,
                "ready_ack": ready,
                "acks": acks,
            }
        )
        # ready가 False여도 전송은 시도한다. 펌웨어가 ACK를 구현하지 않은 단계에서
        # 재생 자체를 막아버리면 시연이 불가능해진다. 대신 로그에 남는다.
        return True

    def _wait_for_ready(self) -> tuple[bool, list[str]]:
        """펌웨어가 stdin을 잡을 때까지 PING을 반복하며 READY를 기다린다.

        정비 창 동안 보낸 PING은 버퍼에 남아 있다가 펌웨어가 읽기 시작하면
        처리되므로, 배너 같은 다른 응답이 오면 계속 재시도한다.
        """
        acks: list[str] = []
        deadline = self.clock() + self.ready_timeout_sec
        while self.clock() < deadline:
            try:
                self._write(frame(CMD_PING))
            except Exception as exc:
                self.last_error = f"ping_failed: {exc}"
                return False, acks
            ack = self._read_ack(min(1.0, max(0.05, deadline - self.clock())))
            if ack:
                acks.append(ack)
                if "READY" in ack.upper():
                    return True, acks
        return False, acks

    def close(self, reason: str = "closed") -> None:
        with self._lock:
            self._close_locked(reason)

    def _close_locked(self, reason: str) -> None:
        if self._serial is None:
            return
        try:
            self._serial.close()
        except Exception:
            pass
        self._serial = None
        self.state = "IDLE"
        self._emit({"type": "pico_audio_disconnected", "reason": reason})

    # ---- 저수준 입출력 -------------------------------------------------------

    def _write(self, data: bytes) -> None:
        if self._serial is None:
            raise PicoAudioError("not connected")
        self._serial.write(data)

    def _read_ack(self, timeout_sec: float) -> str | None:
        """Pico가 보내는 한 줄 응답(READY/STARTED/BUFFER_OK/PLAY_DONE/ERROR)."""
        if self._serial is None:
            return None
        deadline = self.clock() + timeout_sec
        buffer = bytearray()
        while self.clock() < deadline:
            try:
                # read(n)은 n바이트가 모이거나 포트 timeout까지 블록한다.
                # read(64)로 두면 "STARTED\n"(8바이트) 하나를 받으려고 1초를
                # 꽉 기다렸고, 그 1초가 (a) first_audio_ms를 1002ms로 위조하고
                # (b) 청크 전송을 1초 늦춰 펌웨어가 오디오 끝을 0.94초 앞당겨
                # 잘라내게 만들었다. 대기 중인 만큼만 읽는다.
                try:
                    available = int(getattr(self._serial, "in_waiting", 0) or 0)
                except Exception:
                    available = 0
                chunk = self._serial.read(available or 1)
            except Exception as exc:
                self.last_error = f"read_failed: {exc}"
                return None
            if not chunk:
                # A non-blocking transport returns immediately, so yield instead
                # of spinning the CPU until the deadline.
                self.sleep(0.005)
                continue
            buffer.extend(chunk)
            if b"\n" in buffer:
                line, _, _ = bytes(buffer).partition(b"\n")
                return line.decode("ascii", "replace").strip() or None
        return None

    def _emit(self, event: dict[str, Any]) -> None:
        if self.event_sink is None:
            return
        try:
            self.event_sink(event)
        except Exception:
            # 로깅 실패가 재생을 막아서는 안 된다.
            pass

    # ---- 재생 ---------------------------------------------------------------

    @staticmethod
    def _playback_seconds(
        pcm_bytes: int, sample_rate: int, channels: int, bits_per_sample: int
    ) -> float:
        bytes_per_second = max(
            1, sample_rate * max(1, channels) * max(1, bits_per_sample // 8)
        )
        return pcm_bytes / bytes_per_second

    def _set_write_timeout(self, seconds: float) -> None:
        """pyserial 포트에만 적용한다. 테스트용 fake는 이 속성이 없어도 된다."""
        if self._serial is None:
            return
        try:
            self._serial.write_timeout = max(
                self.connect_timeout_sec, float(seconds)
            )
        except Exception:
            pass

    def stop(self) -> bool:
        """진행 중인 재생을 중단시킨다."""
        self._stop_requested = True
        with self._lock:
            if self._serial is None:
                return False
            try:
                self._write(frame(CMD_STOP))
                return True
            except Exception as exc:
                self.last_error = f"stop_failed: {exc}"
                self._close_locked("stop_failed")
                return False

    def play_pcm(
        self,
        pcm: bytes,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        channels: int = 1,
        bits_per_sample: int = 16,
        wait_for_play_done: bool = True,
        led_mode: int = LED_MODE_NORMAL,
    ) -> PicoPlaybackResult:
        """PCM 한 덩어리를 전송한다. 한 번에 하나만 재생된다."""
        result = PicoPlaybackResult(
            ok=False, pcm_bytes=len(pcm), sample_rate=sample_rate
        )
        if not pcm:
            result.reason = "empty_pcm"
            return result
        # 음량은 여기서 한 번만 적용한다. 프레이밍 전이라 청크 경계와 무관하다.
        pcm = scale_pcm(pcm, self.volume)

        with self._lock:
            self._stop_requested = False
            if not self.connect():
                result.reason = self.last_error or "connect_failed"
                return result
            result.device = self.device

            try:
                self.state = "SENDING"
                result.send_started_at = self.clock()
                # Pico는 I2S 실시간 속도(16kHz/16bit = 32KB/s)로만 소비하므로
                # ibuf가 차면 i2s.write가 블록하고 그 역압이 USB로 올라온다.
                # 3.26초 클립이면 Orin의 write가 그만큼 막히므로, 고정 1초
                # 타임아웃으로는 첫 청크부터 실패한다(실측).
                self._set_write_timeout(
                    self._playback_seconds(
                        len(pcm), sample_rate, channels, bits_per_sample
                    )
                    + self.play_done_grace_sec
                )
                self._write(
                    frame(
                        CMD_PLAY_START,
                        play_start_payload(
                            sample_rate,
                            channels,
                            bits_per_sample,
                            len(pcm),
                            led_mode,
                        ),
                    )
                )
                ack = self._read_ack(self.start_ack_timeout_sec)
                if ack:
                    result.acks.append(ack)
                    if "STARTED" in ack.upper():
                        result.started_ack_at = self.clock()
                    if ack.upper().startswith("ERROR"):
                        result.reason = f"start_rejected:{ack}"
                        self._close_locked("start_rejected")
                        return result

                for offset in range(0, len(pcm), self.chunk_bytes):
                    if self._stop_requested:
                        result.reason = "stopped"
                        self.state = "IDLE"
                        return result
                    self._write(
                        frame(
                            CMD_PCM_CHUNK,
                            pcm[offset : offset + self.chunk_bytes],
                        )
                    )
                    result.chunks_sent += 1

                self._write(frame(CMD_PLAY_END))
                result.send_finished_at = self.clock()
                self.state = "PLAYING"
            except Exception as exc:
                result.reason = f"{type(exc).__name__}: {exc}"
                self.last_error = result.reason
                self.reconnect_count += 1
                self._close_locked("write_failed")
                return result

            if wait_for_play_done:
                # 음성 길이 + 여유. 무한 대기하면 상태머신이 멈춘다.
                duration = len(pcm) / max(
                    1, sample_rate * channels * (bits_per_sample // 8)
                )
                done = self._read_ack(duration + self.play_done_grace_sec)
                if done:
                    result.acks.append(done)
                    result.play_done_at = self.clock()
            self.state = "IDLE"

        result.ok = True
        return result

    # ---- 스트리밍 재생 -------------------------------------------------------
    #
    # play_pcm()은 완성된 클립을 요구한다. 서버 TTS는 문장을 만드는 대로
    # PCM을 흘려보내므로(docs/27 4절, 첫 재생 0.9초 단축) 완성을 기다리면 그
    # 이득을 그대로 반납한다. 아래 3개는 PLAY_START(total=0) -> PCM_CHUNK... ->
    # PLAY_END를 쪼개 노출해서 생성 중에 재생을 시작한다.
    #
    # 직렬 포트를 독점해야 하므로 begin_stream이 잠금을 잡고 end_stream 또는
    # abort_stream이 풀어준다. 호출자는 반드시 try/finally로 감싸야 한다.

    def begin_stream(
        self,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        channels: int = 1,
        bits_per_sample: int = 16,
        stream_id: str = "",
        led_mode: int = LED_MODE_NORMAL,
    ) -> PicoStreamSession:
        session = PicoStreamSession(
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=bits_per_sample,
            stream_id=stream_id,
        )
        if not self._lock.acquire(timeout=self.stream_lock_timeout_sec):
            session.reason = "device_busy"
            return session
        self._stream_lock_held = True

        try:
            self._stop_requested = False
            if not self.connect():
                session.reason = self.last_error or "connect_failed"
                self._release_stream_lock()
                return session

            self._set_write_timeout(self.stream_write_timeout_sec)
            session.begun_at = self.clock()
            self._write(
                frame(
                    CMD_PLAY_START,
                    # total=0 = 길이 미선언. 펌웨어가 PLAY_END 시점의 수신량으로
                    # 재생 길이를 역산한다.
                    play_start_payload(
                        sample_rate, channels, bits_per_sample, 0, led_mode
                    ),
                )
            )
            ack = self._read_ack(self.start_ack_timeout_sec)
            if ack:
                session.acks.append(ack)
                if "STARTED" in ack.upper():
                    session.started_ack_at = self.clock()
                if ack.upper().startswith("ERROR"):
                    session.reason = f"start_rejected:{ack}"
                    self._close_locked("stream_start_rejected")
                    self._release_stream_lock()
                    return session
        except Exception as exc:
            session.reason = f"{type(exc).__name__}: {exc}"
            self.last_error = session.reason
            self.reconnect_count += 1
            self._close_locked("stream_start_failed")
            self._release_stream_lock()
            return session

        session.ok = True
        self.state = "STREAMING"
        self._stream = session
        return session

    def feed_stream(self, pcm: bytes) -> bool:
        """PCM 조각을 그대로 밀어넣는다. ibuf 역압으로 블록할 수 있다."""
        session = self._stream
        if session is None:
            self.last_error = "no_active_stream"
            return False
        if not pcm:
            return True
        if self._stop_requested:
            return False
        pcm = scale_pcm(pcm, self.volume)

        try:
            for offset in range(0, len(pcm), self.chunk_bytes):
                self._write(
                    frame(CMD_PCM_CHUNK, pcm[offset : offset + self.chunk_bytes])
                )
                session.chunks_sent += 1
            session.pcm_bytes += len(pcm)
        except Exception as exc:
            session.reason = f"{type(exc).__name__}: {exc}"
            session.ok = False
            self.last_error = session.reason
            self.reconnect_count += 1
            self._close_locked("stream_write_failed")
            self._stream = None
            self._release_stream_lock()
            return False
        return True

    def end_stream(
        self, *, wait_for_play_done: bool = True
    ) -> PicoStreamSession | None:
        session = self._stream
        if session is None:
            return None
        try:
            self._write(frame(CMD_PLAY_END))
            session.ended_at = self.clock()
            self.state = "PLAYING"
            if wait_for_play_done:
                done = self._read_ack(self.stream_play_done_timeout_sec)
                if done:
                    session.acks.append(done)
                    session.play_done_at = self.clock()
                else:
                    session.reason = "play_done_timeout"
        except Exception as exc:
            session.reason = f"{type(exc).__name__}: {exc}"
            session.ok = False
            self.last_error = session.reason
            self.reconnect_count += 1
            self._close_locked("stream_end_failed")
        finally:
            self._stream = None
            self.state = "IDLE"
            self._release_stream_lock()
        return session

    def abort_stream(self, reason: str = "aborted") -> PicoStreamSession | None:
        session = self._stream
        if session is None:
            return None
        session.ok = False
        session.reason = reason
        try:
            self._write(frame(CMD_STOP))
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            self._close_locked("stream_abort_failed")
        finally:
            self._stream = None
            self.state = "IDLE"
            self._release_stream_lock()
        return session

    def _release_stream_lock(self) -> None:
        if self._stream_lock_held:
            self._stream_lock_held = False
            self._lock.release()

    def play_wav(
        self,
        wav_bytes: bytes,
        *,
        target_rate: int = DEFAULT_SAMPLE_RATE,
        led_mode: int = LED_MODE_NORMAL,
    ) -> PicoPlaybackResult:
        try:
            pcm, rate = wav_to_pcm(wav_bytes, target_rate=target_rate)
        except Exception as exc:
            return PicoPlaybackResult(
                ok=False, reason=f"wav_decode_failed: {exc}"
            )
        return self.play_pcm(pcm, sample_rate=rate, led_mode=led_mode)

    def status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "device": self.device,
            "configured_device": self.configured_device,
            "connected": self._serial is not None,
            "chunk_bytes": self.chunk_bytes,
            "volume": self.volume,
            "reconnect_count": self.reconnect_count,
            "ready_ack": self.ready_ack,
            "last_error": self.last_error,
            **device_diagnostic(),
        }
