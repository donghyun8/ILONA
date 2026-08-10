from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

from src.orin.level_alert import LevelAlertCoordinator
from src.orin.phone_audio import PhoneAudioHub


class FakeVoice:
    def __init__(self, controlled: bool = True):
        self.controlled = controlled
        self.calls = []
        self.listen_contexts = []
        self.wake_contexts = []

    def pause_listening(self):
        self.calls.append("pause")
        return self.controlled

    def request_listen(self, *, drowsiness_context=None):
        self.calls.append("listen")
        self.listen_contexts.append(drowsiness_context)
        return self.controlled

    def resume_wake(self, *, drowsiness_context=None):
        self.calls.append("wake")
        self.wake_contexts.append(drowsiness_context)
        return self.controlled


class FakeDynamicVoice(FakeVoice):
    def __init__(self, *, dynamic_ok=True):
        super().__init__()
        self.dynamic_ok = dynamic_ok
        self.dynamic_contexts = []
        self.request_kinds = []

    def request_intervention(
        self, *, drowsiness_context, request_kind="intervention"
    ):
        self.calls.append(request_kind)
        self.dynamic_contexts.append(dict(drowsiness_context))
        self.request_kinds.append(request_kind)
        return {
            "ok": self.dynamic_ok,
            "request_kind": request_kind,
            "request_id": drowsiness_context["request_id"],
            "reason": None if self.dynamic_ok else "server_unavailable",
        }

    def request_listen(self, *, drowsiness_context=None):
        self.calls.append("listen")
        return self.controlled


class LevelAlertCoordinatorTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.wav_path = Path(self.tempdir.name) / "warning.wav"
        with wave.open(str(self.wav_path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(b"\0\0" * 160)
        self.events = []
        self.next_event_id = 10
        self.unsubscribers = []

    def tearDown(self):
        for unsubscribe in self.unsubscribers:
            unsubscribe()
        self.tempdir.cleanup()

    def sink(self, event):
        copied = dict(event)
        copied["event_id"] = self.next_event_id
        self.next_event_id += 1
        self.events.append(copied)
        return copied

    def coordinator(self, voice, state, *, wav_paths=None):
        phone_audio = PhoneAudioHub()
        self.unsubscribers.append(
            phone_audio.subscribe(lambda _metadata, _wav: None)
        )
        return LevelAlertCoordinator(
            phone_audio=phone_audio,
            edge_voice=voice,
            event_sink=self.sink,
            state_provider=lambda: state[0],
            wav_path=self.wav_path,
            wav_paths=wav_paths,
        )

    def test_started_turn_survives_model_state_change(self):
        voice = FakeVoice()
        state = ["LEVEL_1"]
        coordinator = self.coordinator(voice, state)
        result = coordinator.trigger(source="test")
        state[0] = "LEVEL_0"

        self.assertTrue(coordinator.audio_ended(result["event_id"]))
        self.assertEqual(voice.calls, ["pause", "listen"])
        self.assertEqual(
            self.events[-1]["type"], "level1_followup_listen_started"
        )
        self.assertTrue(self.events[-1]["voice_process_controlled"])

    def test_failed_signal_is_reported_as_cancelled(self):
        voice = FakeVoice(controlled=False)
        state = ["LEVEL_1"]
        coordinator = self.coordinator(voice, state)
        result = coordinator.trigger(source="test")

        self.assertFalse(coordinator.audio_ended(result["event_id"]))
        self.assertEqual(
            self.events[-1]["type"], "level1_followup_listen_cancelled"
        )
        self.assertFalse(self.events[-1]["voice_process_controlled"])
        self.assertEqual(
            self.events[-1]["reason"], "edge_voice_process_unavailable"
        )

    def test_higher_level_warning_also_opens_followup_listen(self):
        voice = FakeVoice()
        state = ["LEVEL_2"]
        coordinator = self.coordinator(voice, state)
        result = coordinator.trigger(source="test", level=2)

        self.assertTrue(coordinator.audio_ended(result["event_id"]))
        self.assertEqual(voice.calls, ["pause", "listen"])
        self.assertEqual(
            self.events[-1]["type"], "level_followup_listen_started"
        )
        self.assertEqual(self.events[-1]["level"], 2)

    def test_early_listen_preserves_capture_when_warning_ends(self):
        voice = FakeVoice()
        state = ["LEVEL_1"]
        coordinator = self.coordinator(voice, state)
        # Make timer scheduling deterministic for this unit test, then invoke
        # the same callback the one-second lead timer uses in production.
        coordinator.early_listen_sec = 0.0
        result = coordinator.trigger(source="test")

        self.assertTrue(
            coordinator._start_early_listen(
                event_id=result["event_id"],
                generation=coordinator._generation,
                level=1,
            )
        )
        self.assertEqual(voice.calls, ["pause", "listen"])

        self.assertTrue(coordinator.audio_ended(result["event_id"]))
        # audio_ended must not reset LISTEN, otherwise the first word captured
        # during the warning tail would be discarded.
        self.assertEqual(voice.calls, ["pause", "listen"])
        finished = next(
            event
            for event in reversed(self.events)
            if event["type"] == "warning_playback_finished"
        )
        self.assertTrue(finished["early_listen_active"])

    def test_higher_level_event_preempts_level1_and_queues_replacement(self):
        voice = FakeVoice()
        state = ["LEVEL_1"]
        coordinator = self.coordinator(voice, state)
        # This test isolates level preemption; the tiny fixture WAV would make
        # the production one-second lead fire immediately.
        coordinator.early_listen_sec = 0.0
        first = coordinator.trigger(source="test")

        coordinator.handle_event(
            {
                "type": "higher_level_preempted",
                "from_level": 1,
                "to_level": 2,
            }
        )
        state[0] = "LEVEL_2"
        coordinator.handle_event(
            {
                "type": "warning_action_requested",
                "level": 2,
                "generation_id": 2,
            }
        )

        self.assertFalse(coordinator.audio_ended(first["event_id"]))
        current = coordinator.status()
        self.assertEqual(current["pending_level"], 2)
        self.assertEqual(voice.calls, ["pause", "wake", "pause"])

    def test_completed_lower_warning_does_not_cool_down_higher_level(self):
        voice = FakeVoice()
        state = ["LEVEL_1"]
        coordinator = self.coordinator(voice, state)
        coordinator.cooldown_sec = 60
        first = coordinator.trigger(source="test", level=1)
        coordinator.audio_ended(first["event_id"])

        state[0] = "LEVEL_2"
        second = coordinator.trigger(source="test", level=2)

        self.assertTrue(second["ok"])
        self.assertEqual(coordinator.status()["pending_level"], 2)
        self.assertEqual(coordinator.status()["last_trigger_level"], 2)
        coordinator.cancel("test_cleanup", immediate=True)

    def test_completed_same_level_warning_still_obeys_cooldown(self):
        voice = FakeVoice()
        state = ["LEVEL_2"]
        coordinator = self.coordinator(voice, state)
        coordinator.cooldown_sec = 60
        first = coordinator.trigger(source="test", level=2)
        coordinator.audio_ended(first["event_id"])

        second = coordinator.trigger(source="test", level=2)

        self.assertFalse(second["ok"])
        self.assertEqual(second["reason"], "warning_cooldown")

    def test_new_session_clears_warning_cooldown(self):
        voice = FakeVoice()
        state = ["LEVEL_2"]
        coordinator = self.coordinator(voice, state)
        coordinator.cooldown_sec = 60
        first = coordinator.trigger(source="test", level=2)
        coordinator.audio_ended(first["event_id"])

        coordinator.cancel("new_session", immediate=True)
        second = coordinator.trigger(source="test", level=2)

        self.assertTrue(second["ok"])
        coordinator.cancel("test_cleanup", immediate=True)

    def test_no_phone_client_does_not_claim_playback_started(self):
        coordinator = LevelAlertCoordinator(
            phone_audio=PhoneAudioHub(),
            edge_voice=FakeVoice(),
            event_sink=self.sink,
            state_provider=lambda: "LEVEL_1",
            wav_path=self.wav_path,
        )

        result = coordinator.trigger(source="test")

        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "phone_audio_unavailable")
        self.assertFalse(
            any(
                event.get("type") == "warning_playback_started"
                for event in self.events
            )
        )

    def test_each_level_uses_its_configured_warning_file(self):
        level2_path = Path(self.tempdir.name) / "level2.wav"
        with wave.open(str(level2_path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(b"\1\0" * 320)
        voice = FakeVoice()
        state = ["LEVEL_2"]
        coordinator = self.coordinator(
            voice,
            state,
            wav_paths={2: level2_path},
        )

        result = coordinator.trigger(source="test", level=2)

        self.assertTrue(result["ok"])
        self.assertEqual(result["wav_path"], str(level2_path))
        self.assertEqual(self.events[0]["wav_path"], str(level2_path))
        self.assertEqual(coordinator.status()["pending_level"], 2)
        coordinator.cancel("test_cleanup", immediate=True)

    def rest_stop_coordinator(self, voice, state, rest_area):
        coordinator = self.coordinator(voice, state)
        coordinator.intervention_context_provider = lambda: {
            "schema_version": 2,
            "management_active": True,
            "intervention_count": 2,
            "rest_area": rest_area,
            "rest_place": {
                "rank": 1,
                "name": "장안휴게소",
                "category": "REST_AREA",
                "etaMinutes": 7.0,
                "etaSeconds": 420.0,
                "directionBand": "FORWARD",
            },
        }
        return coordinator

    def request_third_intervention(self, coordinator):
        coordinator.handle_event(
            {
                "type": "warning_action_requested",
                "level": 3,
                "generation_id": 11,
                "management_session_id": 4,
                "required_action": "STRONG_REST_RECOMMENDATION",
                "intervention_index": 3,
                "severe": False,
            }
        )

    def test_third_intervention_sends_rest_stop_alert(self):
        voice = FakeDynamicVoice()
        coordinator = self.rest_stop_coordinator(
            voice,
            ["LEVEL_3"],
            {
                "available": True,
                "name": "장안휴게소",
                "eta_min": 7.0,
                "direction_confirmed": True,
                "stale": False,
            },
        )

        self.request_third_intervention(coordinator)

        self.assertEqual(voice.request_kinds, ["rest_stop_alert"])
        sent = voice.dynamic_contexts[-1]
        self.assertEqual(sent["request_kind"], "rest_stop_alert")
        self.assertEqual(sent["rest_area"]["name"], "장안휴게소")
        self.assertEqual(sent["rest_place"]["etaMinutes"], 7.0)
        self.assertEqual(
            coordinator.status()["dynamic_request"]["request_kind"],
            "rest_stop_alert",
        )

    def test_unavailable_rest_area_falls_back_to_intervention(self):
        voice = FakeDynamicVoice()
        coordinator = self.rest_stop_coordinator(
            voice,
            ["LEVEL_3"],
            {
                "available": False,
                "name": "장안휴게소",
                "eta_min": 7.0,
                "direction_confirmed": False,
                "stale": False,
            },
        )

        self.request_third_intervention(coordinator)

        self.assertEqual(voice.request_kinds, ["intervention"])
        self.assertEqual(
            voice.dynamic_contexts[-1]["request_kind"], "intervention"
        )

    def test_stale_rest_area_falls_back_to_intervention(self):
        voice = FakeDynamicVoice()
        coordinator = self.rest_stop_coordinator(
            voice,
            ["LEVEL_3"],
            {
                "available": True,
                "name": "장안휴게소",
                "eta_min": 7.0,
                "direction_confirmed": True,
                "stale": True,
            },
        )

        self.request_third_intervention(coordinator)

        self.assertEqual(voice.request_kinds, ["intervention"])

    def test_second_intervention_uses_dynamic_server_and_not_level2_wav(self):
        voice = FakeDynamicVoice()
        state = ["LEVEL_2"]
        coordinator = self.coordinator(voice, state)
        coordinator.intervention_context_provider = lambda: {
            "schema_version": 2,
            "management_active": True,
            "intervention_count": 1,
        }

        coordinator.handle_event(
            {
                "type": "warning_action_requested",
                "level": 2,
                "generation_id": 9,
                "management_session_id": 3,
                "required_action": "DIRECT_REMINDER",
                "intervention_index": 2,
                "severe": False,
            }
        )

        status = coordinator.status()
        request = status["dynamic_request"]
        self.assertIsNotNone(request)
        self.assertEqual(voice.calls, ["intervention"])
        self.assertFalse(
            any(e["type"] == "level1_warning_queued" for e in self.events)
        )
        sent = voice.dynamic_contexts[-1]
        self.assertEqual(sent["required_action"], "DIRECT_REMINDER")
        self.assertEqual(sent["intervention_count"], 1)
        self.assertEqual(sent["intervention_index"], 2)
        self.assertEqual(sent["management_session_id"], 3)

        bound = coordinator.accept_dynamic_reply(
            request_id=request["request_id"],
            phone_event_id=88,
        )
        self.assertIsNotNone(bound)
        self.assertFalse(
            any(
                e["type"] == "warning_playback_started"
                for e in self.events
            )
        )
        started = coordinator.dynamic_playback_started(88)
        self.assertIsNotNone(started)
        self.assertTrue(
            any(
                e["type"] == "warning_playback_started"
                for e in self.events
            )
        )
        self.assertTrue(coordinator.dynamic_audio_ended(88))
        self.assertEqual(voice.calls, ["intervention", "listen"])
        self.assertTrue(
            any(
                e["type"] == "warning_playback_finished"
                and e.get("delivery") == "dynamic_server"
                for e in self.events
            )
        )

    def test_dynamic_server_failure_falls_back_to_level2_wav(self):
        level2_path = Path(self.tempdir.name) / "level2-fallback.wav"
        with wave.open(str(level2_path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(b"\1\0" * 320)
        voice = FakeDynamicVoice(dynamic_ok=False)
        state = ["LEVEL_2"]
        coordinator = self.coordinator(
            voice,
            state,
            wav_paths={2: level2_path},
        )

        coordinator.handle_event(
            {
                "type": "warning_action_requested",
                "level": 2,
                "generation_id": 10,
                "management_session_id": 4,
                "required_action": "DIRECT_REMINDER",
                "intervention_index": 2,
                "severe": False,
            }
        )

        queued = [
            e for e in self.events if e["type"] == "level1_warning_queued"
        ]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["wav_path"], str(level2_path))
        self.assertEqual(voice.calls[:3], ["intervention", "wake", "pause"])
        self.assertTrue(
            any(
                e["type"] == "dynamic_intervention_fallback_started"
                for e in self.events
            )
        )
        coordinator.cancel("test_cleanup", immediate=True)

    def test_dynamic_audio_failure_before_playback_uses_cached_fallback(self):
        voice = FakeDynamicVoice()
        state = ["LEVEL_2"]
        coordinator = self.coordinator(voice, state)
        coordinator.handle_event(
            {
                "type": "warning_action_requested",
                "level": 2,
                "generation_id": 11,
                "management_session_id": 5,
                "required_action": "DIRECT_REMINDER",
                "intervention_index": 2,
                "severe": False,
            }
        )
        request = coordinator.status()["dynamic_request"]
        coordinator.accept_dynamic_reply(
            request_id=request["request_id"],
            phone_event_id=91,
        )

        self.assertTrue(
            coordinator.dynamic_audio_ended(91, interrupted=True)
        )

        queued = [
            e for e in self.events if e["type"] == "level1_warning_queued"
        ]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["level"], 2)
        self.assertTrue(
            any(
                e["type"] == "dynamic_intervention_fallback_started"
                and e["reason"] == "dynamic_audio_failed_before_playback"
                for e in self.events
            )
        )
        coordinator.cancel("test_cleanup", immediate=True)

    def test_missing_phone_is_retried_after_client_connects(self):
        phone_audio = PhoneAudioHub()
        coordinator = LevelAlertCoordinator(
            phone_audio=phone_audio,
            edge_voice=FakeVoice(),
            event_sink=self.sink,
            state_provider=lambda: "LEVEL_1",
            wav_path=self.wav_path,
        )
        coordinator.retry_interval_sec = 60
        coordinator.retry_max_sec = 120
        coordinator.handle_event(
            {
                "type": "warning_action_requested",
                "level": 1,
                "generation_id": 7,
            }
        )
        self.assertTrue(coordinator.status()["retry_pending"])

        # Stop the wall-clock timer but retain its payload, then execute the
        # same retry callback deterministically after a phone subscribes.
        with coordinator._lock:
            timer = coordinator._retry_timer
            coordinator._retry_timer = None
        timer.cancel()
        unsubscribe = phone_audio.subscribe(
            lambda _metadata, _wav: None
        )
        self.unsubscribers.append(unsubscribe)
        coordinator._run_retry()

        self.assertFalse(coordinator.status()["retry_pending"])
        self.assertTrue(
            any(
                event.get("type") == "warning_action_retried"
                for event in self.events
            )
        )
        coordinator.cancel("test_cleanup", immediate=True)


if __name__ == "__main__":
    unittest.main()
