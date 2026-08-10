# ILONA 인형 스피커 펌웨어 (Raspberry Pi Pico / MicroPython)
#
# Orin --USB CDC--> Pico --I2S--> MAX98357A --> 인형 내부 스피커
#
# Thonny에서 Pico 파일시스템에 main.py로 저장해야 부팅 시 자동 실행된다.
# (에디터에서 Run만 누르는 것은 저장이 아니다. 저장 후 os.listdir()로 확인할 것.)
#
# 배선
# MAX98357A BCLK -> GP0
# MAX98357A LRC  -> GP1
# MAX98357A DIN  -> GP2
# MAX98357A SD   -> GP28    (앰프 활성 + Left 채널 선택, HIGH)
# MAX98357A GAIN -> 미연결  (9dB)
# MAX98357A VIN  -> Pico VBUS (USB 5V)
# MAX98357A GND  -> Pico GND
# MAX98357A SPK+ / SPK- -> 3W 8Ω 스피커 양 단자
#
# LED 1 -> GP14 -> 220Ω 직렬 저항 -> LED -> GND
# LED 2 -> GP15 -> 220Ω 직렬 저항 -> LED -> GND
#
# 개발 모드 점퍼 -> GP16
#   GP16을 GND에 연결한 채 부팅하면 펌웨어 실행을 건너뛰고 REPL 정비 가능
#
# 프레임 형식 (Orin의 src/orin/pico_audio.py와 동일):
# Magic 4B "AUD0" | Command 1B | PayloadLen 4B(big-endian) | Payload N
#
# PLAY_START payload:
# rate 4B | channels 2B | bits 2B | total 4B | led_mode 1B(optional)
#
# led_mode:
# 0 = LED OFF
# 1 = 일반 대화: 음성 재생 중 LED 고정 ON
# 2 = 졸음 경고: 음성 재생 중 LED 빠른 점멸
#
# 기존 12-byte PLAY_START도 지원하며 led_mode가 없으면 일반 대화(1)로 처리한다.

import struct
import sys
import time

import micropython
from machine import I2S, Pin, Timer


# ── 개발 모드 탈출구 ─────────────────────────────────────────────────────────

# PCM 스트림의 0x03/0x04가 Ctrl-C / Ctrl-D로 해석되어 main.py가 중단되는 문제를
# 막기 위해 정상 실행에서는 REPL keyboard interrupt를 비활성화한다.
# 정비가 필요하면 GP16을 GND에 연결한 상태로 부팅하여 아래 main 실행을 건너뛴다.

DEV_MODE_PIN = 16

if Pin(DEV_MODE_PIN, Pin.IN, Pin.PULL_UP).value() == 0:
    print("DEV MODE: GP%d grounded, firmware skipped" % DEV_MODE_PIN)
    raise SystemExit

micropython.kbd_intr(-1)


# ── I2S / MAX98357A ──────────────────────────────────────────────────────────

PIN_SCK = 0      # MAX98357A BCLK
PIN_WS = 1       # MAX98357A LRC (RP2 MicroPython: ws = sck + 1)
PIN_SD = 2       # MAX98357A DIN
I2S_ID = 0

# MAX98357A SD_MODE.
# GP28을 HIGH로 직접 구동하여 앰프를 활성화하고 Left channel을 선택한다.
# MicroPython I2S.MONO TX는 같은 mono sample을 L/R 양쪽 slot에 기록하므로
# Left 선택 상태에서도 동일한 mono 음성이 출력된다.
PIN_AMP_ENABLE = 28
amp_enable = Pin(PIN_AMP_ENABLE, Pin.OUT, value=1)


# ── LED ──────────────────────────────────────────────────────────────────────

PIN_LED_1 = 14
PIN_LED_2 = 15

# 평상시는 OFF
led1 = Pin(PIN_LED_1, Pin.OUT, value=0)
led2 = Pin(PIN_LED_2, Pin.OUT, value=0)

LED_MODE_OFF = 0
LED_MODE_NORMAL = 1
LED_MODE_WARNING = 2

# 120ms마다 ON/OFF 전환.
# 완전한 ON+OFF 한 주기는 약 240ms로, 초당 약 4.17회 점멸한다.
LED_BLINK_INTERVAL_MS = 120

_led_timer = Timer()


def set_leds(on):
    value = 1 if on else 0
    led1.value(value)
    led2.value(value)


def _blink_leds(timer):
    # Timer callback에서는 GPIO 토글만 수행한다.
    value = 0 if led1.value() else 1
    led1.value(value)
    led2.value(value)


def stop_leds():
    try:
        _led_timer.deinit()
    except Exception:
        pass
    set_leds(False)


def start_leds(mode):
    # 이전 재생의 blink timer가 남아 있으면 제거
    stop_leds()

    if mode == LED_MODE_OFF:
        return

    if mode == LED_MODE_WARNING:
        set_leds(True)
        _led_timer.init(
            period=LED_BLINK_INTERVAL_MS,
            mode=Timer.PERIODIC,
            callback=_blink_leds,
        )
        return

    # NORMAL
    set_leds(True)


# ── 오디오/프로토콜 ──────────────────────────────────────────────────────────

# 16kHz / 16bit / mono에서 약 1.25초 분량
IBUF_BYTES = 40000

MAGIC = b"AUD0"
HEADER_SIZE = 9

CMD_PING = 0x81
CMD_PLAY_START = 0x82
CMD_PCM_CHUNK = 0x83
CMD_PLAY_END = 0x84
CMD_STOP = 0x85
CMD_SET_VOLUME = 0x86

READ_TIMEOUT_MS = 3000

_stdin = sys.stdin.buffer
_stdout = sys.stdout.buffer


def reply(text):
    """Orin이 한 줄 단위로 읽을 응답을 보낸다."""
    try:
        _stdout.write(text.encode() + b"\n")
    except Exception:
        pass


def read_exact(count, timeout_ms=READ_TIMEOUT_MS):
    """정확히 count 바이트를 읽는다. 타임아웃이면 None."""
    chunks = []
    remaining = count
    deadline = time.ticks_add(time.ticks_ms(), timeout_ms)

    while remaining > 0:
        if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
            return None

        piece = _stdin.read(remaining)
        if piece:
            chunks.append(piece)
            remaining -= len(piece)
        else:
            time.sleep_ms(1)

    return b"".join(chunks)


def sync_to_magic():
    """스트림이 어긋났을 때 다음 AUD0 매직까지 재동기화한다."""
    window = bytearray()
    deadline = time.ticks_add(time.ticks_ms(), READ_TIMEOUT_MS)

    while True:
        if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
            return False

        byte = _stdin.read(1)
        if not byte:
            time.sleep_ms(1)
            continue

        window.extend(byte)
        if len(window) > 4:
            del window[0]

        if bytes(window) == MAGIC:
            return True


class Player:
    def __init__(self):
        self.i2s = None
        self.rate = 0
        self.expected = 0
        self.received = 0
        self.started_ms = 0
        self.total_ms = 0
        self.led_mode = LED_MODE_NORMAL

    def start(self, rate, channels, bits, total, led_mode=LED_MODE_NORMAL):
        self.stop()

        if channels != 1:
            reply("ERROR unsupported_channels:%d" % channels)
            return False

        if bits != 16:
            reply("ERROR unsupported_bits:%d" % bits)
            return False

        if led_mode not in (
            LED_MODE_OFF,
            LED_MODE_NORMAL,
            LED_MODE_WARNING,
        ):
            # LED 값 오류 때문에 오디오 재생까지 실패시키지 않는다.
            led_mode = LED_MODE_NORMAL

        try:
            self.i2s = I2S(
                I2S_ID,
                sck=Pin(PIN_SCK),
                ws=Pin(PIN_WS),
                sd=Pin(PIN_SD),
                mode=I2S.TX,
                bits=bits,
                format=I2S.MONO,
                rate=rate,
                ibuf=IBUF_BYTES,
            )
        except Exception as exc:
            reply("ERROR i2s_init:%s" % exc)
            self.i2s = None
            return False

        self.rate = rate
        self.expected = total
        self.received = 0

        # PLAY_START와 첫 PCM 사이의 호스트 지연을 재생 길이에 포함하지 않는다.
        # 실제 첫 PCM이 I2S에 들어가는 feed() 시점부터 시간을 잰다.
        self.started_ms = 0
        self.total_ms = int(total / max(1, rate * 2) * 1000)
        self.led_mode = led_mode

        # 매 재생마다 앰프 활성/Left channel 상태를 확정
        amp_enable.value(1)

        # LED는 PLAY_START 시점이 아니라 첫 PCM부터 시작한다.
        reply("STARTED")
        return True

    def feed(self, payload):
        if self.i2s is None:
            # PLAY_START 실패 시 청크마다 ERROR를 쌓지 않는다.
            return

        try:
            if self.started_ms == 0:
                self.started_ms = time.ticks_ms()
                start_leds(self.led_mode)

            # I2S 버퍼가 차면 write에서 블록하여 USB 송신에 역압을 건다.
            self.i2s.write(payload)
            self.received += len(payload)

        except Exception as exc:
            reply("ERROR i2s_write:%s" % exc)
            self.stop()

    def finish(self):
        if self.i2s is None:
            reply("ERROR no_active_stream")
            return

        # stop()이 카운터를 초기화하므로 먼저 보존
        received = self.received
        expected = self.expected

        total_ms = self.total_ms

        # total=0 스트리밍 경로는 실제 수신한 PCM byte 수로 재생 길이를 역산
        if not expected:
            total_ms = int(received / max(1, self.rate * 2) * 1000)

        if self.started_ms:
            remaining = total_ms - time.ticks_diff(
                time.ticks_ms(), self.started_ms
            )
            if remaining > 0:
                time.sleep_ms(remaining + 60)

        self.stop()

        # total=0이면 실제 받은 byte 수를 기대치로 보고
        reply("PLAY_DONE %d/%d" % (received, expected or received))

    def stop(self):
        if self.i2s is not None:
            try:
                self.i2s.deinit()
            except Exception:
                pass
            self.i2s = None

        stop_leds()

        self.rate = 0
        self.received = 0
        self.expected = 0
        self.started_ms = 0
        self.total_ms = 0
        self.led_mode = LED_MODE_NORMAL


def main():
    player = Player()
    reply("READY")

    while True:
        header = read_exact(HEADER_SIZE, timeout_ms=60000)

        if header is None:
            if player.i2s is not None:
                player.stop()
                reply("ERROR stream_timeout")
            continue

        if header[:4] != MAGIC:
            if not sync_to_magic():
                continue

            rest = read_exact(HEADER_SIZE - 4)
            if rest is None:
                continue
            header = MAGIC + rest

        command = header[4]
        (length,) = struct.unpack(">I", header[5:9])

        payload = b""
        if length:
            payload = read_exact(length)
            if payload is None:
                player.stop()
                reply("ERROR payload_timeout")
                continue

        if command == CMD_PING:
            reply("READY")

        elif command == CMD_PLAY_START:
            if len(payload) < 12:
                reply("ERROR bad_start_payload")
                continue

            rate, channels, bits, total = struct.unpack(">IHHI", payload[:12])

            # 13번째 byte가 있으면 LED mode.
            # 기존 12-byte PLAY_START는 일반 대화 모드로 하위 호환.
            if len(payload) >= 13:
                led_mode = payload[12]
            else:
                led_mode = LED_MODE_NORMAL

            player.start(
                rate,
                channels,
                bits,
                total,
                led_mode=led_mode,
            )

        elif command == CMD_PCM_CHUNK:
            player.feed(payload)

        elif command == CMD_PLAY_END:
            player.finish()

        elif command == CMD_STOP:
            player.stop()
            reply("STOPPED")

        elif command == CMD_SET_VOLUME:
            # MAX98357A 음량은 GAIN 하드웨어 핀으로 결정한다.
            reply("BUFFER_OK volume_ignored")

        else:
            reply("ERROR unknown_command:%d" % command)


try:
    main()

except Exception as exc:
    # fatal 상태에서는 LED OFF, 원인은 Orin 로그에 남긴다.
    stop_leds()
    reply("ERROR fatal:%s" % exc)
