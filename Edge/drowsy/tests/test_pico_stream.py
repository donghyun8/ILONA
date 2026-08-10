import queue
import unittest

from src.orin.pico_stream import PicoStreamSink


class FakeClient:
    """PicoAudioClient의 스트리밍 API만 흉내낸다."""

    def __init__(self, *, start_ok=True, feed_ok=True):
        self.start_ok = start_ok
        self.feed_ok = feed_ok
        self.calls = []
        self.fed = b""
        self.last_error = None
        self.play_start_totals = []
        self.wav_ok = True

    def begin_stream(
        self, *, sample_rate, channels, bits_per_sample, stream_id, led_mode=1
    ):
        self.last_led_mode = led_mode
        self.calls.append(("begin", sample_rate, stream_id))

        class Session:
            ok = self.start_ok
            reason = None if self.start_ok else "connect_failed"

            def as_event(self, **extra):
                return {"ok": self.ok, "reason": self.reason, **extra}

        return Session()

    def feed_stream(self, pcm):
        self.calls.append(("feed", len(pcm)))
        if not self.feed_ok:
            self.last_error = "write_failed"
            return False
        self.fed += pcm
        return True

    def end_stream(self, *, wait_for_play_done=True):
        self.calls.append(("end", wait_for_play_done))

        class Session:
            ok = True
            reason = None

            def as_event(self, **extra):
                return {"ok": True, "reason": None, **extra}

        return Session()

    def abort_stream(self, reason="aborted"):
        self.calls.append(("abort", reason))
        return None

    def play_wav(self, wav_bytes, **kwargs):
        self.calls.append(("play_wav", len(wav_bytes)))
        self.last_led_mode = kwargs.get("led_mode")

        class Result:
            ok = self.wav_ok
            reason = None if self.wav_ok else "wav_decode_failed"

            def as_event(self, **extra):
                return {"ok": self.ok, "reason": self.reason, **extra}

        return Result()


def drain(sink):
    """writer 스레드 없이 큐에 쌓인 것을 동기적으로 처리한다."""
    while True:
        try:
            kind, metadata, pcm = sink._queue.get_nowait()
        except queue.Empty:
            return
        if kind == "__shutdown__":
            return
        sink._handle(kind, metadata, pcm)


def start_meta(stream_id="s1", rate=16000):
    return {
        "stream_id": stream_id,
        "utterance_id": "u1",
        "sample_rate": rate,
        "channels": 1,
        "sample_format": "s16le",
    }


class PicoStreamSinkTest(unittest.TestCase):
    def test_disabled_sink_ignores_everything(self):
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=False)

        sink.on_stream_event("start", start_meta(), None)
        sink.on_stream_event("chunk", start_meta(), b"\x00\x01" * 100)
        drain(sink)

        self.assertEqual(client.calls, [])

    def test_stream_is_relayed_start_chunk_end(self):
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)
        pcm = b"\x10\x20" * 512

        sink.on_stream_event("start", start_meta(), None)
        sink.on_stream_event("chunk", start_meta(), pcm)
        sink.on_stream_event("end", start_meta(), None)
        drain(sink)

        kinds = [call[0] for call in client.calls]
        self.assertEqual(kinds, ["begin", "feed", "end"])
        self.assertEqual(client.fed, pcm)
        self.assertEqual(sink.streams_played, 1)
        self.assertIsNone(sink._active_stream_id)

    def test_subscriber_never_blocks_on_the_serial_write(self):
        # 허브는 HTTP 핸들러 스레드에서 동기 호출한다. 여기서 Pico에 직접 쓰면
        # 클립 길이만큼(실측 3초) 서버의 PCM POST가 막힌다.
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)

        sink.on_stream_event("start", start_meta(), None)
        sink.on_stream_event("chunk", start_meta(), b"\x00\x00" * 100)

        self.assertEqual(client.calls, [])
        self.assertEqual(sink._queue.qsize(), 2)

    def test_chunks_for_an_unknown_stream_are_dropped(self):
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)

        sink.on_stream_event("chunk", start_meta("orphan"), b"\x00\x00" * 8)
        drain(sink)

        self.assertEqual(client.calls, [])

    def test_new_stream_preempts_the_active_one(self):
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)

        sink.on_stream_event("start", start_meta("s1"), None)
        sink.on_stream_event("start", start_meta("s2"), None)
        drain(sink)

        self.assertIn(("abort", "preempted_by_new_stream"), client.calls)
        self.assertEqual(sink._active_stream_id, "s2")

    def test_cancel_aborts_and_releases(self):
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)

        sink.on_stream_event("start", start_meta(), None)
        sink.on_stream_event(
            "cancel", {"stream_id": "s1", "reason": "new_session"}, None
        )
        drain(sink)

        self.assertIn(("abort", "new_session"), client.calls)
        self.assertIsNone(sink._active_stream_id)

    def test_failed_start_blocks_the_rest_of_the_stream(self):
        client = FakeClient(start_ok=False)
        sink = PicoStreamSink(client, enabled=True)

        sink.on_stream_event("start", start_meta(), None)
        drain(sink)
        sink.on_stream_event("chunk", start_meta(), b"\x00\x00" * 8)
        drain(sink)

        self.assertEqual([c[0] for c in client.calls], ["begin"])
        self.assertEqual(sink.streams_failed, 1)

    def test_queue_overflow_cancels_instead_of_stitching(self):
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True, queue_maxsize=8)

        sink.on_stream_event("start", start_meta(), None)
        for _ in range(40):
            sink.on_stream_event("chunk", start_meta(), b"\x00\x00" * 8)

        self.assertGreater(sink.dropped_chunks, 0)
        # 넘친 뒤 도착한 청크는 더 이상 큐에 들어가지 않는다.
        self.assertLessEqual(sink._queue.qsize(), sink._queue.maxsize)

    def test_resampling_keeps_ratecv_state_across_chunks(self):
        # 청크마다 상태를 새로 시작하면 경계에서 위상이 끊겨 딸깍거린다.
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True, target_rate=16000)

        sink.on_stream_event("start", start_meta(rate=32000), None)
        sink.on_stream_event("chunk", start_meta(), b"\x00\x10" * 256)
        drain(sink)
        state_after_first = sink._ratecv_state
        sink.on_stream_event("chunk", start_meta(), b"\x00\x10" * 256)
        drain(sink)

        self.assertIsNotNone(state_after_first)
        self.assertEqual(len(client.fed), 512)  # 32k -> 16k, 절반

    def test_no_resampling_when_rates_match(self):
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True, target_rate=16000)
        pcm = b"\x00\x10" * 256

        sink.on_stream_event("start", start_meta(rate=16000), None)
        sink.on_stream_event("chunk", start_meta(), pcm)
        drain(sink)

        self.assertEqual(client.fed, pcm)
        self.assertIsNone(sink._ratecv_state)

    def test_stalled_stream_is_released(self):
        # 잠금을 잡은 채 방치하면 다음 스트림과 /pico/test까지 막힌다.
        now = [100.0]
        client = FakeClient()
        sink = PicoStreamSink(
            client, enabled=True, stale_stream_sec=5.0, clock=lambda: now[0]
        )

        sink.on_stream_event("start", start_meta(), None)
        drain(sink)
        now[0] += 6.0
        sink._expire_stale_stream()

        self.assertIn(("abort", "stream_stalled"), client.calls)

    def test_phone_chunks_are_muted_while_pico_owns_output(self):
        sink = PicoStreamSink(FakeClient(), enabled=True, mute_phone=True)

        self.assertFalse(sink.should_forward_to_phone("chunk"))
        # 폰 UI가 재생 상태를 표시할 수 있게 나머지는 통과시킨다.
        for kind in ("start", "end", "cancel"):
            self.assertTrue(sink.should_forward_to_phone(kind))

    def test_phone_keeps_audio_when_pico_is_off_or_not_muting(self):
        for enabled, mute in ((False, True), (True, False), (False, False)):
            sink = PicoStreamSink(
                FakeClient(), enabled=enabled, mute_phone=mute
            )
            self.assertTrue(
                sink.should_forward_to_phone("chunk"),
                msg=f"enabled={enabled} mute_phone={mute}",
            )

    def test_cancel_active_works_after_disabling(self):
        # 토글로 끄는 순간에도 직렬 잠금은 반납되어야 한다.
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)
        sink.on_stream_event("start", start_meta(), None)
        drain(sink)

        sink.enabled = False
        sink.cancel_active("pico_stream_disabled")
        drain(sink)

        self.assertIn(("abort", "pico_stream_disabled"), client.calls)

    def test_writer_thread_survives_a_handler_exception(self):
        class Exploding(FakeClient):
            def begin_stream(self, **kwargs):
                raise RuntimeError("boom")

        sink = PicoStreamSink(Exploding(), enabled=True)
        sink.on_stream_event("start", start_meta(), None)
        kind, metadata, pcm = sink._queue.get_nowait()
        try:
            sink._handle(kind, metadata, pcm)
        except RuntimeError:
            pass
        else:
            self.fail("_handle이 예외를 삼키면 _run의 보호가 검증되지 않는다")

        # _run이 예외를 잡고 계속 도는지 확인한다.
        sink.start()
        sink.on_stream_event("start", start_meta(), None)
        sink.close(timeout=2.0)
        self.assertIsNotNone(sink.last_error)


class PicoWavFallbackTest(unittest.TestCase):
    def test_play_wav_async_does_not_block_the_caller(self):
        # 호출자가 상태머신 스레드일 수 있다. 여기서 3초를 기다리면 감시가 멈춘다.
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)

        self.assertTrue(sink.play_wav_async(b"RIFFfake", label="level1_warning"))

        self.assertEqual(client.calls, [])
        self.assertEqual(sink._queue.qsize(), 1)

    def test_writer_plays_the_wav_and_notifies_completion(self):
        done = []
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)

        sink.play_wav_async(b"RIFFfake", on_done=lambda: done.append(True))
        drain(sink)

        self.assertIn(("play_wav", 8), client.calls)
        self.assertEqual(sink.wavs_played, 1)
        self.assertEqual(done, [True])

    def test_completion_fires_even_when_playback_fails(self):
        # 알리지 않으면 경고 사다리가 이 개입에 걸린 채 멈춘다.
        done = []
        client = FakeClient()
        client.wav_ok = False
        sink = PicoStreamSink(client, enabled=True)

        sink.play_wav_async(b"RIFFfake", on_done=lambda: done.append(True))
        drain(sink)

        self.assertEqual(sink.wavs_failed, 1)
        self.assertEqual(done, [True])

    def test_warning_preempts_an_active_reply_stream(self):
        # 스트림이 직렬 잠금을 잡고 있으면 play_wav가 잠금에서 막힌다.
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=True)

        sink.on_stream_event("start", start_meta(), None)
        drain(sink)
        sink.play_wav_async(b"RIFFfake")
        drain(sink)

        kinds = [call[0] for call in client.calls]
        self.assertEqual(kinds.index("abort") + 1, kinds.index("play_wav"))
        self.assertIn(("abort", "preempted_by_warning"), client.calls)

    def test_disabled_sink_refuses_wav_playback(self):
        client = FakeClient()
        sink = PicoStreamSink(client, enabled=False)

        self.assertFalse(sink.play_wav_async(b"RIFFfake"))
        self.assertEqual(sink._queue.qsize(), 0)


class PicoStreamProtocolTest(unittest.TestCase):
    def test_play_start_declares_unknown_total(self):
        # 스트리밍은 총 길이를 미리 모른다. total=0이 그 신호이고 펌웨어가
        # PLAY_END 시점의 수신량으로 재생 길이를 역산한다.
        from src.orin.pico_audio import parse_play_start_payload
        from src.orin.pico_audio import PicoAudioClient

        written = []

        class FakeSerial:
            is_open = True
            timeout = 1.0
            write_timeout = 1.0
            in_waiting = 0

            def write(self, data):
                written.append(bytes(data))
                return len(data)

            def read(self, size=1):
                return b"STARTED\n"

            def reset_input_buffer(self):
                pass

            def reset_output_buffer(self):
                pass

            def close(self):
                pass

        client = PicoAudioClient(
            device="/dev/fake",
            serial_factory=lambda *a, **k: FakeSerial(),
        )
        client.ready_ack = True
        session = client.begin_stream(sample_rate=16000, stream_id="s1")
        self.assertTrue(session.ok)

        # written[0]은 connect()의 PING이다. 명령 바이트로 PLAY_START를 찾는다.
        from src.orin.pico_audio import CMD_PLAY_START

        frames = [f for f in written if len(f) > 4 and f[4] == CMD_PLAY_START]
        self.assertEqual(len(frames), 1)
        parsed = parse_play_start_payload(frames[0][9:])
        self.assertEqual(parsed["total_pcm_bytes"], 0)
        self.assertEqual(parsed["sample_rate"], 16000)
        client.abort_stream("test_done")

    def test_streaming_lock_is_released_on_end(self):
        # 잠금이 남으면 이후 재생과 /pico/test가 전부 막힌다.
        class FakeSerial:
            is_open = True
            timeout = 1.0
            write_timeout = 1.0
            in_waiting = 0

            def write(self, data):
                return len(data)

            def read(self, size=1):
                return b"STARTED\n"

            def reset_input_buffer(self):
                pass

            def reset_output_buffer(self):
                pass

            def close(self):
                pass

        from src.orin.pico_audio import PicoAudioClient

        client = PicoAudioClient(
            device="/dev/fake",
            serial_factory=lambda *a, **k: FakeSerial(),
        )
        client.ready_ack = True
        client.begin_stream(sample_rate=16000, stream_id="s1")
        self.assertTrue(client._stream_lock_held)
        client.end_stream(wait_for_play_done=False)

        self.assertFalse(client._stream_lock_held)
        self.assertTrue(client._lock.acquire(timeout=0.5))
        client._lock.release()


class FirmwareStreamingContractTest(unittest.TestCase):
    def _firmware(self):
        from _paths import PICO_FIRMWARE

        if not PICO_FIRMWARE.is_file():
            raise unittest.SkipTest(
                f"Pico 펌웨어를 찾지 못했다 ({PICO_FIRMWARE}). "
                "ILONA_PICO_FIRMWARE 로 경로를 지정하면 이 테스트가 돈다."
            )
        return PICO_FIRMWARE.read_text()

    def test_unknown_total_derives_duration_from_received_bytes(self):
        finish = self._firmware().split("def finish(")[1].split("def stop(")[0]

        self.assertIn("if not expected:", finish)
        self.assertIn("received / max(1, self.rate * 2)", finish)
        # total_ms가 0이면 곧바로 deinit해서 클립 전체가 잘린다.
        self.assertIn("total_ms - time.ticks_diff(", finish)

    def test_play_done_stays_parseable_for_unknown_total(self):
        finish = self._firmware().split("def finish(")[1].split("def stop(")[0]

        self.assertIn("expected or received", finish)


if __name__ == "__main__":
    unittest.main()
