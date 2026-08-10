from __future__ import annotations

import ast
import re
import unittest

from src.orin import pico_audio
from _paths import PICO_FIRMWARE


def firmware_source() -> str:
    if not PICO_FIRMWARE.is_file():
        raise unittest.SkipTest(
            f"Pico 펌웨어를 찾지 못했다 ({PICO_FIRMWARE}). "
            "ILONA_PICO_FIRMWARE 로 경로를 지정하면 이 테스트가 돈다."
        )
    return PICO_FIRMWARE.read_text(encoding="utf-8")


def firmware_constants() -> dict[str, int]:
    return {
        name: int(value, 16)
        for name, value in re.findall(
            r"^(CMD_\w+) = (0x[0-9A-Fa-f]+)", firmware_source(), re.M
        )
    }


class FirmwareContractTest(unittest.TestCase):
    """The Pico firmware and the host client are one protocol in two files.

    They cannot import each other — one runs on MicroPython — so the numbering
    is pinned here instead. A silent mismatch would look like "no sound" with
    healthy-looking logs on both sides.
    """

    def test_firmware_parses(self):
        ast.parse(firmware_source())

    def test_command_bytes_match_the_host(self):
        constants = firmware_constants()
        self.assertTrue(constants, "firmware exposes no CMD_* constants")
        for name, value in constants.items():
            self.assertEqual(
                value, getattr(pico_audio, name), f"{name} differs"
            )

    def test_every_host_command_is_handled(self):
        source = firmware_source()
        for name in (
            "CMD_PING",
            "CMD_PLAY_START",
            "CMD_PCM_CHUNK",
            "CMD_PLAY_END",
            "CMD_STOP",
            "CMD_SET_VOLUME",
        ):
            self.assertIn(f"command == {name}", source, name)

    def test_magic_and_header_size_match(self):
        source = firmware_source()
        self.assertIn('MAGIC = b"AUD0"', source)
        self.assertIn("HEADER_SIZE = 9", source)
        self.assertEqual(pico_audio.MAGIC, b"AUD0")
        self.assertEqual(pico_audio.HEADER_SIZE, 9)

    def test_play_start_layout_matches(self):
        """Host packs >IHHIB (13B, +led_mode); firmware reads 12B or 13B.

        구형 12바이트도 펌웨어가 계속 받아야 한다(led_mode=1 처리). 호스트가
        13바이트를 보내는데 펌웨어가 12바이트만 안다면 이 테스트가 잡는다.
        """
        self.assertEqual(pico_audio.PLAY_START_STRUCT.format, ">IHHIB")
        self.assertEqual(pico_audio.PLAY_START_STRUCT.size, 13)
        self.assertEqual(pico_audio.PLAY_START_STRUCT_LEGACY.format, ">IHHI")
        source = firmware_source()
        self.assertIn('struct.unpack(">IHHI", payload[:12])', source)
        self.assertIn("payload[12] if len(payload) >= 13", source)
        self.assertIn("if len(payload) < 12", source)

    def test_led_contract_matches_spec(self):
        """LED 규칙(2026-08-08): 평상시 OFF, 첫 PCM 부터 모드 동작, 종료 소등."""
        source = firmware_source()
        # 평상시 OFF - 핀 초기값부터
        self.assertIn("Pin(PIN_LED_1, Pin.OUT, value=0)", source)
        # 점등은 PLAY_START 가 아니라 첫 PCM 시점
        self.assertIn("LED_MODE_WARNING = 2", source)
        self.assertIn("LED_BLINK_MS", source)
        # 종료 시 무조건 소등 (stop() 안)
        self.assertIn("set_leds(False)", source)
        # 호스트 상수와 값 일치
        self.assertEqual(pico_audio.LED_MODE_OFF, 0)
        self.assertEqual(pico_audio.LED_MODE_NORMAL, 1)
        self.assertEqual(pico_audio.LED_MODE_WARNING, 2)

    def test_keyboard_interrupt_is_disabled(self):
        """PCM contains 0x03 bytes; without this they raise KeyboardInterrupt."""
        self.assertIn("micropython.kbd_intr(-1)", firmware_source())

    def test_protection_is_enabled_before_any_io(self):
        """A timed maintenance window left kbd_intr live while PCM could arrive.

        0x03/0x04 inside PCM then killed or soft-rebooted the board, and once
        dead it stayed in the REPL until a power cycle — observed as "device
        present, no acks, no sound" across several runs. Guard the ordering.
        """
        source = firmware_source()
        guard = source.index("micropython.kbd_intr(-1)")

        self.assertLess(guard, source.index("def reply("))
        self.assertLess(guard, source.index("def read_exact("))
        self.assertLess(guard, source.index("def main("))

    def test_no_timed_maintenance_window(self):
        source = firmware_source()

        self.assertNotIn("maintenance_window", source)
        self.assertNotIn("MAINTENANCE_WINDOW_MS", source)
        # A physical jumper replaces it, so there is still a way into the REPL.
        self.assertIn("DEV_MODE_PIN", source)

    def test_pcm_chunks_do_not_reply_per_chunk(self):
        """100+ ERROR lines would be read back as acks and stall USB TX."""
        source = firmware_source()
        feed = source.split("def feed(")[1].split("def finish(")[0]

        self.assertNotIn("ERROR no_active_stream", feed)

    def test_firmware_replies_with_the_documented_acks(self):
        source = firmware_source()
        for ack in ("READY", "STARTED", "PLAY_DONE", "ERROR"):
            self.assertIn(f'"{ack}', source, ack)

    def test_firmware_waits_for_the_audio_to_actually_end(self):
        """Closing I2S immediately truncates the tail of the sentence, but
        guessing from buffer occupancy overshot: min(received, IBUF_BYTES)
        always picked the whole buffer on clips over 40KB, so PLAY_DONE arrived
        1.75s late (5.01s for a 3.26s clip). PLAY_DONE gates the intervention
        count and the next observation window, so that error stretches the whole
        warning ladder. Derive the end from PLAY_START instead."""
        source = firmware_source()
        finish = source.split("def finish(")[1].split("def stop(")[0]

        self.assertIn("self.total_ms", finish)
        self.assertIn("self.started_ms", finish)
        self.assertNotIn("min(received, IBUF_BYTES)", finish)

    def test_amplifier_enable_pin_is_driven_high(self):
        """MAX98357A's SD pin is shutdown *and* channel select.

        <0.16V mutes, 0.77-1.4V selects Right, >1.4V selects Left. MicroPython's
        I2S.MONO writes into the left slot, so anything but Left is silence. The
        pin is wired to GP28 here and RP2040 boots every GPIO as a floating
        input, which left the amplifier muted while PLAY_DONE reported every
        byte delivered — silence with clean logs on both sides.
        """
        source = firmware_source()

        self.assertIn("PIN_AMP_ENABLE = 28", source)
        self.assertIn(
            "Pin(PIN_AMP_ENABLE, Pin.OUT, value=1)", source
        )

    def test_amplifier_is_re_enabled_on_every_playback(self):
        start = firmware_source().split("def start(")[1].split("def feed(")[0]

        self.assertIn("amp_enable.value(1)", start)

    def test_playback_clock_starts_at_first_chunk_not_play_start(self):
        # PLAY_START 기준으로 재면 호스트가 ack를 기다리는 동안 흐른 시간까지
        # 재생 시간에 포함되어 오디오 끝이 그만큼 잘린다(실측 0.94초 절단).
        source = firmware_source()
        start = source.split("def start(")[1].split("def feed(")[0]
        feed = source.split("def feed(")[1].split("def finish(")[0]

        self.assertIn("self.started_ms = 0", start)
        self.assertNotIn("self.started_ms = time.ticks_ms()", start)
        self.assertIn("self.total_ms", start)
        self.assertIn("if self.started_ms == 0:", feed)
        self.assertIn("self.started_ms = time.ticks_ms()", feed)

    def test_finish_waits_out_the_remaining_audio(self):
        finish = firmware_source().split("def finish(")[1].split("def stop(")[0]

        # 선언 길이(total_ms)는 스트리밍에서 수신량으로 대체되므로 지역 변수다.
        self.assertIn("total_ms - time.ticks_diff(", finish)
        self.assertIn("if self.started_ms", finish)


if __name__ == "__main__":
    unittest.main()
