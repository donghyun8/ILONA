import unittest

from src.orin.warning_audio import WarningAudioRouter


class FakePhoneAudio:
    def __init__(self, connected=0):
        self.connected = connected
        self.published = []

    def status(self):
        return {"connected_clients": self.connected, "queued": 0}

    def publish(self, wav_bytes, *, event_id, kind, priority, interrupt, **extra):
        self.published.append((event_id, kind, len(wav_bytes)))
        return {
            "reply_id": len(self.published),
            "event_id": event_id,
            "kind": kind,
            "priority": priority,
            "interrupt": interrupt,
            "delivered_clients": self.connected,
        }


class FakePicoSink:
    def __init__(self, *, available=True, accept=True):
        self._available = available
        self._accept = accept
        self.plays = []

    def available(self):
        return self._available

    def play_wav_async(
        self, wav_bytes, *, on_started=None, on_done=None, label=""
    ):
        self.plays.append((len(wav_bytes), label, on_done, on_started))
        return self._accept


class WarningAudioRouterTest(unittest.TestCase):
    def test_pico_is_preferred_when_available(self):
        phone = FakePhoneAudio(connected=2)
        pico = FakePicoSink(available=True)
        router = WarningAudioRouter(phone, pico)

        self.assertEqual(router.target(), "pico")
        router.publish(b"RIFFfake", event_id=7, kind="level1_warning")

        self.assertEqual(len(pico.plays), 1)
        self.assertEqual(phone.published, [])

    def test_falls_back_to_phone_when_pico_unavailable(self):
        phone = FakePhoneAudio(connected=1)
        pico = FakePicoSink(available=False)
        router = WarningAudioRouter(phone, pico)

        self.assertEqual(router.target(), "phone")
        router.publish(b"RIFFfake", event_id=7, kind="level1_warning")

        self.assertEqual(len(pico.plays), 0)
        self.assertEqual(len(phone.published), 1)

    def test_reports_a_client_so_warnings_are_not_skipped_without_a_phone(self):
        # level_alert는 connected_clients가 0이면 phone_audio_unavailable로
        # 경고를 포기한다. 인형만 있는 구성에서 그러면 소리가 아예 없어진다.
        phone = FakePhoneAudio(connected=0)
        router = WarningAudioRouter(phone, FakePicoSink(available=True))

        status = router.status()

        self.assertEqual(status["connected_clients"], 1)
        self.assertEqual(status["target"], "pico")
        self.assertEqual(status["phone_connected_clients"], 0)

    def test_phone_target_reports_the_real_client_count(self):
        phone = FakePhoneAudio(connected=0)
        router = WarningAudioRouter(phone, FakePicoSink(available=False))

        self.assertEqual(router.status()["connected_clients"], 0)
        self.assertEqual(router.status()["target"], "phone")

    def test_play_done_hands_the_ladder_forward(self):
        # 폰의 audio_ended와 동일한 경로로 넘겨야 개입 카운트와 다음 관찰 창이
        # 정확한 시점에 확정된다.
        started, ended = [], []
        pico = FakePicoSink(available=True)
        router = WarningAudioRouter(
            FakePhoneAudio(),
            pico,
            on_pico_started=lambda eid, kind: started.append((eid, kind)),
            on_pico_ended=lambda eid, kind: ended.append((eid, kind)),
        )

        router.publish(b"RIFFfake", event_id=42, kind="level2_warning")
        _, _, on_done, on_started = pico.plays[0]
        on_started()
        on_done()

        self.assertEqual(started, [(42, "level2_warning")])
        self.assertEqual(ended, [(42, "level2_warning")])

    def test_completion_source_distinguishes_the_doll_from_the_phone(self):
        # 로그의 completion_source가 phone_audio_ended로 남으면 어느 장치가
        # 사다리를 넘겼는지 구분되지 않는다.
        import inspect

        from src.orin.level_alert import LevelAlertCoordinator

        signature = inspect.signature(LevelAlertCoordinator.audio_ended)
        self.assertIn("source", signature.parameters)
        self.assertEqual(
            signature.parameters["source"].default, "phone_audio_ended"
        )

        from pathlib import Path

        runtime = (
            Path(__file__).resolve().parents[1] / "orin_runtime.py"
        ).read_text()
        self.assertIn('source="pico_play_done"', runtime)

    def test_publish_metadata_matches_the_phone_contract(self):
        # level_alert가 reply_id/priority/interrupt를 결과에 담아 쓰므로 빠지면
        # KeyError로 경고 전달이 깨진다.
        router = WarningAudioRouter(FakePhoneAudio(), FakePicoSink())

        meta = router.publish(
            b"RIFFfake", event_id=3, kind="level3_warning", priority=103,
            interrupt=True,
        )

        for key in ("reply_id", "priority", "interrupt", "delivered_clients"):
            self.assertIn(key, meta)
        self.assertEqual(meta["priority"], 103)
        self.assertTrue(meta["interrupt"])
        self.assertEqual(meta["target"], "pico")

    def test_queue_rejection_is_reported_as_zero_delivery(self):
        router = WarningAudioRouter(
            FakePhoneAudio(), FakePicoSink(available=True, accept=False)
        )

        meta = router.publish(b"RIFFfake", event_id=1, kind="level1_warning")

        self.assertEqual(meta["delivered_clients"], 0)

    def test_router_counts_each_target(self):
        pico = FakePicoSink(available=True)
        router = WarningAudioRouter(FakePhoneAudio(connected=1), pico)

        router.publish(b"a" * 8, event_id=1, kind="level1_warning")
        pico._available = False
        router.publish(b"a" * 8, event_id=2, kind="level1_warning")

        status = router.router_status()
        self.assertEqual(status["pico_publishes"], 1)
        self.assertEqual(status["phone_publishes"], 1)
        self.assertEqual(status["last_target"], "phone")


class LifecycleOwnershipTest(unittest.TestCase):
    def test_phone_and_pico_share_one_lifecycle_implementation(self):
        # 두 경로가 각자 구현을 들고 있으면 한쪽만 조용히 낡는다. 실측에서 인형이
        # 재생할 때 start_action이 아예 안 불렸다.
        from pathlib import Path

        runtime = (
            Path(__file__).resolve().parents[1] / "orin_runtime.py"
        ).read_text()

        self.assertIn("def _playback_started_lifecycle(", runtime)
        self.assertIn("def _playback_ended_lifecycle(", runtime)
        # 폰 핸들러와 인형 경로가 같은 함수를 부른다.
        self.assertGreaterEqual(
            runtime.count("_playback_started_lifecycle("), 3
        )
        self.assertGreaterEqual(runtime.count("_playback_ended_lifecycle("), 3)

    def test_complete_wav_replies_go_through_the_router(self):
        # 서버는 현재 완성 WAV를 보낸다(PCM 스트림 이벤트 0건 실측). 이 경로가
        # 라우터를 안 거치면 인형을 켜도 응답이 폰에서 난다.
        from pathlib import Path

        runtime = (
            Path(__file__).resolve().parents[1] / "orin_runtime.py"
        ).read_text()
        publish_reply = runtime.split("def publish_reply(")[1].split(
            "metadata = publish_reply("
        )[0]

        self.assertIn("warning_audio.publish(", publish_reply)
        self.assertNotIn("phone_audio.publish(", publish_reply)


class PlaybackOwnershipTest(unittest.TestCase):
    def _sink(self, **kwargs):
        from src.orin.pico_stream import PicoStreamSink

        class Client:
            def status(self_inner):
                return {"connected": True}

        return PicoStreamSink(Client(), **kwargs)

    def test_pico_owns_playback_only_when_the_phone_is_muted(self):
        # 둘 다 재생 경계를 보고하면 개입이 두 번 확정된다.
        self.assertTrue(
            self._sink(enabled=True, mute_phone=True).owns_playback()
        )
        self.assertFalse(
            self._sink(enabled=True, mute_phone=False).owns_playback()
        )
        self.assertFalse(
            self._sink(enabled=False, mute_phone=True).owns_playback()
        )

    def test_stream_boundaries_are_reported_when_owning_playback(self):
        seen = []
        sink = self._sink(
            enabled=True,
            mute_phone=True,
            on_playback_event=lambda phase, meta, interrupted=False: seen.append(
                (phase, meta.get("event_id"), interrupted)
            ),
        )
        sink._notify_playback("started", {"event_id": 5, "kind": "voice_reply"})

        self.assertEqual(seen, [("started", 5, False)])

    def test_no_report_when_the_phone_still_plays(self):
        seen = []
        sink = self._sink(
            enabled=True,
            mute_phone=False,
            on_playback_event=lambda *a, **k: seen.append(a),
        )
        sink._notify_playback("started", {"event_id": 5})

        self.assertEqual(seen, [])


class LevelAlertUsesOnlyTheRoutedContractTest(unittest.TestCase):
    def test_level_alert_touches_nothing_beyond_status_and_publish(self):
        # 라우터는 PhoneAudioHub의 두 메서드만 흉내낸다. level_alert가 다른 것을
        # 쓰기 시작하면 인형 경로가 조용히 깨지므로 여기서 잠근다.
        import re
        from pathlib import Path

        source = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "orin"
            / "level_alert.py"
        ).read_text()
        used = set(re.findall(r"self\.phone_audio\.([a-zA-Z_]+)", source))

        self.assertEqual(used, {"status", "publish"})


class PicoSinkAvailabilityTest(unittest.TestCase):
    def _sink(self, status, *, enabled=True):
        from src.orin.pico_stream import PicoStreamSink

        class Client:
            def status(self_inner):
                return status

        return PicoStreamSink(Client(), enabled=enabled)

    def test_connected_device_is_available(self):
        self.assertTrue(self._sink({"connected": True}).available())

    def test_resolved_writable_device_is_available_before_first_open(self):
        # 첫 재생에서 열기 때문에 connected만 보면 항상 불가로 나온다.
        sink = self._sink(
            {
                "connected": False,
                "resolved": "/dev/pico_audio",
                "candidates": [
                    {"path": "/dev/pico_audio", "exists": True, "writable": True}
                ],
            }
        )
        self.assertTrue(sink.available())

    def test_permission_blocked_device_is_not_available(self):
        sink = self._sink(
            {
                "connected": False,
                "permission_blocked": True,
                "resolved": "/dev/pico_audio",
                "candidates": [
                    {"path": "/dev/pico_audio", "exists": True, "writable": False}
                ],
            }
        )
        self.assertFalse(sink.available())

    def test_missing_device_is_not_available(self):
        sink = self._sink({"connected": False, "resolved": None})
        self.assertFalse(sink.available())

    def test_disabled_sink_is_never_available(self):
        sink = self._sink({"connected": True}, enabled=False)
        self.assertFalse(sink.available())


if __name__ == "__main__":
    unittest.main()
