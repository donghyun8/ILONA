from __future__ import annotations

import io
import struct
import unittest
import wave

from src.orin.pico_audio import (
    CMD_PCM_CHUNK,
    CMD_PING,
    CMD_PLAY_END,
    CMD_PLAY_START,
    CMD_STOP,
    HEADER_SIZE,
    MAGIC,
    PicoAudioClient,
    device_diagnostic,
    frame,
    parse_play_start_payload,
    pcm_to_target,
    wav_to_pcm,
)


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class FakeSerial:
    """Records every framed write so the protocol can be decoded back."""

    def __init__(self, path, baudrate, timeout, *, acks=None, fail_after=None):
        self.path = path
        self.baudrate = baudrate
        self.timeout = timeout
        self.written = bytearray()
        self.closed = False
        self.writes = 0
        self._acks = list(acks or [])
        self._fail_after = fail_after

    def write(self, data):
        self.writes += 1
        if self._fail_after is not None and self.writes > self._fail_after:
            raise OSError("device disconnected")
        self.written.extend(data)
        return len(data)

    def read(self, size=1):
        if not self._acks:
            return b""
        return self._acks.pop(0)

    def close(self):
        self.closed = True


def decode_frames(buffer: bytes):
    """(command, payload) 목록으로 되돌린다."""
    out = []
    offset = 0
    while offset + HEADER_SIZE <= len(buffer):
        magic, command, length = struct.unpack_from(">4sBI", buffer, offset)
        assert magic == MAGIC, magic
        offset += HEADER_SIZE
        out.append((command, bytes(buffer[offset : offset + length])))
        offset += length
    return out


def make_wav(sample_rate=32000, channels=1, width=2, seconds=0.05):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(sample_rate)
        out.writeframes(b"\x00\x01" * int(sample_rate * seconds) * channels)
    return buffer.getvalue()


class FramingTest(unittest.TestCase):
    """Binary PCM and text commands share one CDC pipe, so the header is fixed
    length rather than newline delimited."""

    def test_frame_roundtrip(self):
        payload = b"\x01\x02\x03"
        decoded = decode_frames(frame(CMD_PCM_CHUNK, payload))

        self.assertEqual(decoded, [(CMD_PCM_CHUNK, payload)])

    def test_pcm_containing_newlines_survives(self):
        """A newline-delimited protocol would split this chunk in half."""
        payload = b"\x00\n\xff\n" * 16
        decoded = decode_frames(frame(CMD_PCM_CHUNK, payload))

        self.assertEqual(decoded[0][1], payload)

    def test_play_start_payload_roundtrip(self):
        parsed = parse_play_start_payload(
            frame(
                CMD_PLAY_START,
                struct.pack(">IHHIB", 16000, 1, 16, 125440, 2),
            )[HEADER_SIZE:]
        )

        self.assertEqual(parsed["sample_rate"], 16000)
        self.assertEqual(parsed["channels"], 1)
        self.assertEqual(parsed["bits_per_sample"], 16)
        self.assertEqual(parsed["led_mode"], 2)

    def test_legacy_12_byte_play_start_still_parses(self):
        """구형 12바이트는 led_mode=1(일반 대화)로 읽혀야 한다 - 펌웨어와 동일 규칙."""
        parsed = parse_play_start_payload(
            struct.pack(">IHHI", 16000, 1, 16, 125440)
        )

        self.assertEqual(parsed["total_pcm_bytes"], 125440)
        self.assertEqual(parsed["led_mode"], 1)
        self.assertEqual(parsed["total_pcm_bytes"], 125440)


class ConversionTest(unittest.TestCase):
    """ffmpeg is not installed on this Jetson, so conversion uses audioop."""

    def test_downsamples_32k_to_16k(self):
        pcm, rate = wav_to_pcm(make_wav(32000, seconds=1.0))

        self.assertEqual(rate, 16000)
        # 1s of 16kHz 16-bit mono is 32000 bytes; allow ratecv's edge handling.
        self.assertAlmostEqual(len(pcm), 32000, delta=64)

    def test_mixes_stereo_down_to_mono(self):
        pcm, rate = wav_to_pcm(make_wav(16000, channels=2, seconds=0.5))

        self.assertEqual(rate, 16000)
        self.assertAlmostEqual(len(pcm), 16000, delta=64)

    def test_widens_8bit_samples(self):
        pcm, _ = pcm_to_target(b"\x80" * 100, 16000, 1, 1, 16000)

        self.assertEqual(len(pcm), 200)

    def test_already_target_format_is_untouched(self):
        source = b"\x01\x02" * 100
        pcm, rate = pcm_to_target(source, 16000, 1, 2, 16000)

        self.assertEqual(pcm, source)
        self.assertEqual(rate, 16000)


class PlaybackTest(unittest.TestCase):
    def client(self, **kwargs):
        self.serials = []
        # The firmware answers PING with READY; without it the host keeps
        # retrying for ready_timeout_sec (that path has its own test).
        kwargs.setdefault("acks", [b"READY\n"])

        def factory(path, baudrate, timeout):
            serial = FakeSerial(path, baudrate, timeout, **kwargs)
            self.serials.append(serial)
            return serial

        clock = FakeClock()
        return PicoAudioClient(
            device="/dev/fake",
            chunk_bytes=1024,
            serial_factory=factory,
            clock=clock,
            # Empty reads must not spin: advance the fake clock instead.
            sleep=clock.advance,
        )

    def test_play_pcm_sends_start_chunks_then_end(self):
        client = self.client()
        pcm = b"\x00\x01" * 1536  # 3072 bytes -> 3 chunks

        result = client.play_pcm(pcm, wait_for_play_done=False)

        self.assertTrue(result.ok)
        self.assertEqual(result.chunks_sent, 3)
        commands = [c for c, _ in decode_frames(self.serials[0].written)]
        self.assertEqual(commands[0], CMD_PING)
        start = commands.index(CMD_PLAY_START)
        self.assertEqual(
            commands[start + 1 : start + 4], [CMD_PCM_CHUNK] * 3
        )
        self.assertEqual(commands[-1], CMD_PLAY_END)

    def test_start_declares_the_total_length(self):
        client = self.client()
        pcm = b"\x00\x01" * 500

        client.play_pcm(pcm, wait_for_play_done=False)

        frames = decode_frames(self.serials[0].written)
        start = next(p for c, p in frames if c == CMD_PLAY_START)
        self.assertEqual(
            parse_play_start_payload(start)["total_pcm_bytes"], len(pcm)
        )

    def test_chunks_reassemble_into_the_original_pcm(self):
        client = self.client()
        pcm = bytes(range(256)) * 12

        client.play_pcm(pcm, wait_for_play_done=False)

        frames = decode_frames(self.serials[0].written)
        rebuilt = b"".join(p for c, p in frames if c == CMD_PCM_CHUNK)
        self.assertEqual(rebuilt, pcm)

    def test_empty_pcm_is_rejected_without_opening_the_port(self):
        client = self.client()

        result = client.play_pcm(b"")

        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "empty_pcm")
        self.assertEqual(self.serials, [])

    def test_disconnect_mid_send_reports_and_closes(self):
        """A cable pulled mid-warning must not leave the port half open."""
        client = self.client(fail_after=3)

        result = client.play_pcm(b"\x00\x01" * 4096, wait_for_play_done=False)

        self.assertFalse(result.ok)
        self.assertIn("OSError", result.reason)
        self.assertEqual(client.reconnect_count, 1)
        self.assertTrue(self.serials[0].closed)
        self.assertIsNone(client.device and client._serial)

    def test_start_error_ack_aborts_before_sending_pcm(self):
        # First ack completes the READY handshake, second rejects the start.
        client = self.client(acks=[b"READY\n", b"ERROR busy\n"])

        result = client.play_pcm(b"\x00\x01" * 2048, wait_for_play_done=False)

        self.assertFalse(result.ok)
        self.assertTrue(result.reason.startswith("start_rejected"))
        commands = [c for c, _ in decode_frames(self.serials[0].written)]
        self.assertNotIn(CMD_PCM_CHUNK, commands)

    def test_stop_sends_a_stop_frame(self):
        client = self.client()
        client.connect()

        self.assertTrue(client.stop())

        commands = [c for c, _ in decode_frames(self.serials[0].written)]
        self.assertIn(CMD_STOP, commands)

    def test_missing_device_falls_back_instead_of_raising(self):
        """Pico availability must never break the drowsiness state machine."""
        client = PicoAudioClient(device="/dev/definitely-not-here")

        result = client.play_pcm(b"\x00\x01" * 64)

        self.assertFalse(result.ok)
        self.assertIsNotNone(result.reason)


class ReadyHandshakeTest(unittest.TestCase):
    """PCM must wait for READY.

    The firmware keeps a 5s maintenance window open on boot so Thonny can still
    interrupt it, and kbd_intr is live during that window. PCM contains 0x04
    bytes, so sending early soft-reboots the board: the observed ack was the
    MicroPython banner and only 2 chunks got out. The PING frame itself is
    control-character free, so it is safe to send during the window.
    """

    def build(self, acks, ready_timeout_sec=8.0):
        serials = []
        clock = FakeClock()

        def factory(path, baudrate, timeout):
            serial = FakeSerial(path, baudrate, timeout, acks=list(acks))
            serials.append(serial)
            return serial

        client = PicoAudioClient(
            device="/dev/fake",
            serial_factory=factory,
            clock=clock,
            sleep=clock.advance,
            ready_timeout_sec=ready_timeout_sec,
        )
        return client, serials

    def test_ping_frame_has_no_repl_control_bytes(self):
        for byte in frame(CMD_PING):
            self.assertNotIn(byte, (0x01, 0x02, 0x03, 0x04))

    def test_ready_ack_is_recorded(self):
        client, _ = self.build([b"READY\n"])

        self.assertTrue(client.connect())
        self.assertTrue(client.ready_ack)

    def test_banner_is_retried_until_ready(self):
        """A reboot banner means the REPL answered, not the firmware."""
        client, serials = self.build(
            [b"MicroPython v1.28.0 on 2026-04-06; Pico\n", b"READY\n"]
        )

        client.connect()

        self.assertTrue(client.ready_ack)
        pings = [
            c
            for c, _ in decode_frames(serials[0].written)
            if c == CMD_PING
        ]
        self.assertGreaterEqual(len(pings), 2)

    def test_silence_gives_up_but_still_allows_playback(self):
        """Firmware without ACKs must not block the demo entirely."""
        client, _ = self.build([], ready_timeout_sec=1.0)

        self.assertTrue(client.connect())
        self.assertFalse(client.ready_ack)

    def test_status_exposes_ready_ack(self):
        client, _ = self.build([b"READY\n"])
        client.connect()

        self.assertTrue(client.status()["ready_ack"])


class ReplSafetyTest(unittest.TestCase):
    """Command bytes must not collide with MicroPython REPL control codes.

    0x01 Ctrl-A enters raw REPL, 0x03 Ctrl-C interrupts, 0x04 Ctrl-D soft
    reboots. With the original 0x01-0x06 numbering the PING answered
    "raw REPL; CTRL-B to exit" and no PCM chunk ever left the host.
    """

    def test_all_commands_are_above_the_control_range(self):
        for name, value in (
            ("PING", CMD_PING),
            ("PLAY_START", CMD_PLAY_START),
            ("PCM_CHUNK", CMD_PCM_CHUNK),
            ("PLAY_END", CMD_PLAY_END),
            ("STOP", CMD_STOP),
        ):
            self.assertGreaterEqual(value, 0x80, name)

    def test_commands_are_distinct(self):
        commands = [
            CMD_PING,
            CMD_PLAY_START,
            CMD_PCM_CHUNK,
            CMD_PLAY_END,
            CMD_STOP,
        ]
        self.assertEqual(len(set(commands)), len(commands))


class BackpressureTest(unittest.TestCase):
    """Pico drains at I2S real-time speed, so the host write blocks."""

    def test_write_timeout_covers_the_clip_duration(self):
        opened = []

        class TimeoutTrackingSerial(FakeSerial):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.write_timeout = None
                opened.append(self)

        clock = FakeClock()
        client = PicoAudioClient(
            device="/dev/fake",
            serial_factory=lambda p, b, t: TimeoutTrackingSerial(p, b, t),
            clock=clock,
            sleep=clock.advance,
        )
        # 3.26s of 16kHz mono 16-bit, same as level1.wav.
        pcm = b"\x00\x01" * 52160

        client.play_pcm(pcm, wait_for_play_done=False)

        self.assertGreaterEqual(opened[0].write_timeout, 3.26)

    def test_playback_seconds_matches_the_pcm_rate(self):
        self.assertAlmostEqual(
            PicoAudioClient._playback_seconds(104320, 16000, 1, 16),
            3.26,
            places=2,
        )


class DiagnosticTest(unittest.TestCase):
    def test_distinguishes_missing_from_permission_blocked(self):
        report = device_diagnostic(("/dev/definitely-not-here",))
        self.assertIsNone(report["resolved"])
        self.assertFalse(report["permission_blocked"])
        self.assertIsNone(report["hint"])

    def test_real_device_state_is_reported(self):
        """On this Jetson /dev/ttyACM0 exists but orin is not in dialout."""
        report = device_diagnostic()
        entries = {e["path"]: e for e in report["candidates"]}
        self.assertIn("/dev/ttyACM0", entries)
        if entries["/dev/ttyACM0"]["exists"] and not entries[
            "/dev/ttyACM0"
        ]["writable"]:
            self.assertTrue(report["permission_blocked"])
            self.assertIn("dialout", report["hint"])


if __name__ == "__main__":
    unittest.main()


class VolumeScalingTest(unittest.TestCase):
    """Jetson에서 미리 감쇠해 보낸다. 펌웨어/GAIN 핀을 안 건드려도 된다."""

    def _pcm(self, *samples):
        import struct

        return struct.pack("<%dh" % len(samples), *samples)

    def test_attenuation_scales_amplitude(self):
        import audioop

        from src.orin.pico_audio import scale_pcm

        pcm = self._pcm(10000, -10000, 30000, 0)
        scaled = scale_pcm(pcm, 0.7)

        self.assertEqual(audioop.max(scaled, 2), 21000)
        self.assertEqual(len(scaled), len(pcm))

    def test_unity_volume_returns_the_input_untouched(self):
        from src.orin.pico_audio import scale_pcm

        pcm = self._pcm(1234, -4321)
        self.assertIs(scale_pcm(pcm, 1.0), pcm)

    def test_gain_above_unity_is_clamped(self):
        # int16을 넘기면 클리핑된다. 증폭은 하드웨어 GAIN 핀의 몫이다.
        import audioop

        from src.orin.pico_audio import _clamp_volume, scale_pcm

        self.assertEqual(_clamp_volume(1.5), 1.0)
        pcm = self._pcm(30000, -30000)
        self.assertEqual(audioop.max(scale_pcm(pcm, 4.0), 2), 30000)

    def test_negative_and_zero_volume_produce_silence(self):
        import audioop

        from src.orin.pico_audio import scale_pcm

        pcm = self._pcm(20000, -20000)
        for volume in (0.0, -1.0):
            self.assertEqual(audioop.rms(scale_pcm(pcm, volume), 2), 0)

    def test_garbage_volume_falls_back_to_unity(self):
        from src.orin.pico_audio import _clamp_volume

        for value in (None, "loud", float("nan")):
            self.assertEqual(_clamp_volume(value), 1.0)

    def test_odd_length_pcm_is_passed_through(self):
        # 홀수 바이트는 프레임이 깨진 것이다. 조용히 왜곡시키지 않는다.
        from src.orin.pico_audio import scale_pcm

        broken = b"\x01\x02\x03"
        self.assertEqual(scale_pcm(broken, 0.5), broken)

    def test_empty_pcm_is_safe(self):
        from src.orin.pico_audio import scale_pcm

        self.assertEqual(scale_pcm(b"", 0.5), b"")

    def test_client_exposes_volume_in_status(self):
        from src.orin.pico_audio import PicoAudioClient

        client = PicoAudioClient(device="/dev/fake", volume=0.7)
        self.assertEqual(client.status()["volume"], 0.7)

    def test_client_clamps_a_constructor_volume(self):
        from src.orin.pico_audio import PicoAudioClient

        self.assertEqual(
            PicoAudioClient(device="/dev/fake", volume=9.0).volume, 1.0
        )

    def test_runtime_exposes_a_live_volume_control(self):
        # 귀로 맞춰야 하는 값이라 재시작 없이 바꿀 수 있어야 한다.
        from pathlib import Path

        runtime = (
            Path(__file__).resolve().parents[1] / "orin_runtime.py"
        ).read_text()

        self.assertIn('@app.post("/api/orin/pico/volume")', runtime)
        self.assertIn('ILONA_PICO_VOLUME', runtime)
