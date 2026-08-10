from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

from src.orin.intervention_control import InterventionControl
from src.orin.level_alert import LevelAlertCoordinator
from src.orin.phone_audio import PhoneAudioHub


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds: float):
        self.value += seconds


class FakeVoice:
    def __init__(self):
        self.calls: list[str] = []

    def pause_listening(self):
        self.calls.append("pause")
        return True

    def request_listen(self, *, drowsiness_context=None):
        self.calls.append("listen")
        return True

    def resume_wake(self, *, drowsiness_context=None):
        self.calls.append("wake")
        return True


def detector_status(level: int) -> dict:
    return {
        "escalation_level": level,
        "face_found": True,
        "intervention_valid": True,
        "drowsy": level > 0,
        "ear": 0.12 if level else 0.3,
        "ear_baseline": 0.3,
        "eye_closed_duration": 0.8 if level else 0.0,
        "perclos": 0.3 if level else 0.0,
        "head_reliable": True,
    }


class InterventionIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        wav_path = Path(self.tempdir.name) / "warning.wav"
        with wave.open(str(wav_path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(b"\0\0" * 160)
        self.clock = FakeClock()
        self.control = InterventionControl(
            {
                "debounce_window_sec": 1.0,
                "debounce_ratio": 0.7,
                "min_valid_samples": 4,
                "debounce_min_span_sec": 0.3,
                "post_warning_window_sec": 0.4,
                "post_warning_min_valid_samples": 5,
                "management_window_sec": 0.4,
                "management_min_valid_ratio": 0.7,
                "management_min_valid_samples": 4,
                "management_drowsy_ratio": 0.5,
                "management_clear_ratio": 0.15,
                "recovery_required_clear_windows": 3,
                "reentry_cooldown_sec": 0.5,
            },
            clock=self.clock,
        )
        self.voice = FakeVoice()
        self.events: list[dict] = []
        self.next_id = 1
        self.phone_audio = PhoneAudioHub()
        self.unsubscribe_phone = self.phone_audio.subscribe(
            lambda _metadata, _wav: None
        )
        self.coordinator = LevelAlertCoordinator(
            phone_audio=self.phone_audio,
            edge_voice=self.voice,
            event_sink=self.sink,
            state_provider=lambda: f"LEVEL_{self.control.accepted_level}",
            wav_path=wav_path,
        )

    def tearDown(self):
        self.coordinator.cancel("test_cleanup", immediate=True)
        self.unsubscribe_phone()
        self.tempdir.cleanup()

    def sink(self, event):
        copied = dict(event)
        copied.setdefault("event_id", self.next_id)
        self.next_id += 1
        self.events.append(copied)
        self.dispatch(copied)
        return copied

    def dispatch(self, event):
        self.coordinator.handle_event(event)
        if event.get("type") == "warning_playback_started":
            for generated in self.control.queue_action(
                level=int(event["level"]),
                warning_event_id=int(event["warning_event_id"]),
                generation_id=event.get("action_generation_id"),
                management_session_id=event.get("management_session_id"),
                required_action=event.get("required_action"),
                intervention_index=event.get("intervention_index"),
            ):
                self.sink(generated)
            for generated in self.control.start_action(
                level=int(event["level"]),
                warning_event_id=int(event["warning_event_id"]),
                generation_id=event.get("action_generation_id"),
                management_session_id=event.get("management_session_id"),
                required_action=event.get("required_action"),
                intervention_index=event.get("intervention_index"),
            ):
                self.sink(generated)
        elif event.get("type") == "warning_playback_finished":
            for generated in self.control.complete_action(
                level=int(event["level"]),
                reason=str(event.get("completion_source")),
            ):
                self.sink(generated)

    def feed(self, level: int, count: int):
        for _ in range(count):
            _accepted, events = self.control.update(detector_status(level))
            for event in events:
                self.sink(event)
            self.clock.advance(0.1)

    def queued_warnings(self):
        return [e for e in self.events if e.get("type") == "level1_warning_queued"]

    def test_three_safe_windows_finish_management_without_new_warning(self):
        self.feed(3, 5)
        first = self.coordinator.status()["pending_event_id"]
        self.assertIsNotNone(first)
        self.assertEqual(self.control.accepted_level, 1)

        self.assertTrue(self.coordinator.audio_ended(first))
        self.feed(0, 15)

        self.assertFalse(self.control.management_active)
        self.assertEqual(self.control.accepted_level, 0)
        self.assertEqual([e["level"] for e in self.queued_warnings()], [1])

    def test_escalation_waits_for_warning_end_and_moves_one_step(self):
        self.feed(3, 5)
        first = self.coordinator.status()["pending_event_id"]
        self.feed(3, 30)
        self.assertEqual(self.control.intervention_count, 1)
        self.assertEqual([e["level"] for e in self.queued_warnings()], [1])

        self.assertTrue(self.coordinator.audio_ended(first))
        self.feed(3, 5)

        self.assertEqual(self.control.intervention_count, 2)
        self.assertEqual([e["level"] for e in self.queued_warnings()], [1, 2])
        self.assertEqual(self.control.active_action["audio_level"], 2)
        self.assertEqual(
            self.control.active_action["required_action"],
            "DIRECT_REMINDER",
        )


if __name__ == "__main__":
    unittest.main()
