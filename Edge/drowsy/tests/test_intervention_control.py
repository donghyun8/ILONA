from __future__ import annotations

import unittest

from src.orin.intervention_control import InterventionControl


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds: float):
        self.value += seconds


def status(drowsy: bool, **overrides):
    result = {
        "escalation_level": 3 if drowsy else 0,
        "face_found": True,
        "metrics_valid": True,
        "intervention_valid": True,
        "drowsy": drowsy,
        "ear": 0.12 if drowsy else 0.3,
        "eye_closed_duration": 1.0 if drowsy else 0.0,
        "perclos": 0.4 if drowsy else 0.0,
        "yawning": False,
        "nod_active": False,
        "looking_away": False,
        "occluded_head_drop": False,
        "head_reliable": True,
    }
    result.update(overrides)
    return result


class InterventionControlTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.control = InterventionControl(
            {
                "debounce_window_sec": 0.4,
                "debounce_ratio": 0.7,
                "min_valid_samples": 4,
                "debounce_min_span_sec": 0.3,
                "management_window_sec": 0.4,
                "management_min_valid_ratio": 0.7,
                "management_min_valid_samples": 4,
                "management_drowsy_ratio": 0.5,
                "management_clear_ratio": 0.15,
                "recovery_required_clear_windows": 3,
                "reentry_cooldown_sec": 0.5,
                "severe_eye_closed_sec": 3.0,
                "severe_alarm_cooldown_sec": 0.4,
            },
            clock=self.clock,
        )

    def feed(self, drowsy: bool, count: int, **overrides):
        events = []
        for _ in range(count):
            _, current = self.control.update(status(drowsy, **overrides))
            events.extend(current)
            self.clock.advance(0.1)
        return events

    def trigger(self):
        events = self.feed(True, 5)
        self.assertTrue(self.control.management_active)
        self.assertIsNotNone(self.control.pending_action)
        return events

    def start_warning(self):
        pending = dict(self.control.pending_action or {})
        self.assertTrue(pending)
        warning_event_id = 100 + int(pending["generation_id"])
        self.control.queue_action(
            level=int(pending["audio_level"]),
            warning_event_id=warning_event_id,
            generation_id=int(pending["generation_id"]),
            management_session_id=int(pending["management_session_id"]),
            required_action=str(pending["required_action"]),
            intervention_index=int(pending["intervention_index"]),
        )
        return self.control.start_action(
            level=int(pending["audio_level"]),
            warning_event_id=warning_event_id,
            generation_id=int(pending["generation_id"]),
            management_session_id=int(pending["management_session_id"]),
            required_action=str(pending["required_action"]),
            intervention_index=int(pending["intervention_index"]),
        )

    def finish_warning(self):
        active = dict(self.control.active_action or {})
        self.assertTrue(active)
        return self.control.complete_action(
            level=int(active["audio_level"]),
            reason="phone_audio_ended",
        )

    def deliver_warning(self):
        started = self.start_warning()
        finished = self.finish_warning()
        return started + finished

    def test_single_spike_does_not_open_management(self):
        self.feed(False, 5)
        self.feed(True, 1)
        self.assertFalse(self.control.management_active)

    def test_initial_trigger_opens_session_and_requests_but_does_not_count(self):
        events = self.trigger()

        self.assertEqual(self.control.management_session_id, 1)
        self.assertEqual(self.control.intervention_count, 0)
        self.assertFalse(hasattr(self.control, "risk_streak"))
        self.assertTrue(
            any(e["type"] == "drowsiness_management_started" for e in events)
        )
        request = next(
            e for e in events if e["type"] == "warning_action_requested"
        )
        self.assertEqual(request["required_action"], "INITIAL_ALERT")
        self.assertEqual(request["intervention_index"], 1)

    def test_count_commits_only_on_actual_playback_start(self):
        self.trigger()
        pending = dict(self.control.pending_action)

        queued = self.control.queue_action(
            level=1,
            warning_event_id=101,
            generation_id=pending["generation_id"],
        )
        self.assertEqual(self.control.intervention_count, 0)
        self.assertTrue(
            any(e["type"] == "intervention_delivery_queued" for e in queued)
        )

        started = self.control.start_action(
            level=1,
            warning_event_id=101,
            generation_id=pending["generation_id"],
        )
        self.assertEqual(self.control.intervention_count, 1)
        self.assertTrue(
            any(e["type"] == "intervention_delivered" for e in started)
        )

        duplicate = self.control.start_action(
            level=1,
            warning_event_id=999,
            generation_id=pending["generation_id"],
        )
        self.assertEqual(duplicate, [])
        self.assertEqual(self.control.intervention_count, 1)

    def test_unconfirmed_delivery_does_not_count_or_stall(self):
        self.trigger()
        pending = dict(self.control.pending_action)
        self.control.queue_action(
            level=1,
            warning_event_id=101,
            generation_id=pending["generation_id"],
        )

        events = self.control.complete_action(
            level=1,
            reason="duration_fallback",
        )

        self.assertEqual(self.control.intervention_count, 0)
        self.assertIsNone(self.control.pending_action)
        self.assertEqual(self.control.recovery_state, "OBSERVING")
        self.assertTrue(
            any(
                e["type"] == "intervention_delivery_unconfirmed"
                for e in events
            )
        )

    def test_drowsy_window_requests_next_warning_without_preincrement(self):
        self.trigger()
        self.deliver_warning()

        events = self.feed(True, 5)
        self.assertEqual(self.control.intervention_count, 1)
        request = next(
            e for e in events if e["type"] == "warning_action_requested"
        )
        self.assertEqual(request["required_action"], "DIRECT_REMINDER")
        self.assertEqual(request["intervention_index"], 2)

        self.start_warning()
        self.assertEqual(self.control.intervention_count, 2)

    def test_action_policy_is_count_based_and_caps_speech_policy(self):
        expected = [
            "INITIAL_ALERT",
            "DIRECT_REMINDER",
            "STRONG_REST_RECOMMENDATION",
            "REST_STOP_GUIDANCE",
            "REST_STOP_GUIDANCE",
        ]
        actual = [
            self.control.select_required_action(index)
            for index in range(1, 6)
        ]
        self.assertEqual(actual, expected)

    def test_three_consecutive_clear_windows_finish_session(self):
        self.trigger()
        self.deliver_warning()

        first = self.feed(False, 5)
        self.assertEqual(self.control.recovery_clear_count, 1)
        self.assertTrue(self.control.management_active)
        second = self.feed(False, 5)
        self.assertEqual(self.control.recovery_clear_count, 2)
        final = self.feed(False, 5)

        self.assertFalse(self.control.management_active)
        self.assertEqual(self.control.intervention_count, 0)
        self.assertEqual(self.control.recovery_clear_count, 0)
        self.assertTrue(
            any(
                e["type"] == "drowsiness_management_finished"
                for e in first + second + final
            )
        )

    def test_uncertain_breaks_clear_streak_without_warning(self):
        self.trigger()
        self.deliver_warning()
        self.feed(False, 5)
        self.feed(False, 5)
        self.assertEqual(self.control.recovery_clear_count, 2)

        events = []
        for drowsy in [True, False, False, False]:
            events.extend(self.feed(drowsy, 1))

        self.assertEqual(self.control.last_window_result, "UNCERTAIN")
        self.assertEqual(self.control.recovery_clear_count, 0)
        self.assertIsNone(self.control.pending_action)
        self.assertFalse(
            any(e["type"] == "warning_action_requested" for e in events)
        )

    def test_unknown_neither_recovers_nor_warns(self):
        self.trigger()
        self.deliver_warning()
        self.feed(False, 5)
        self.assertEqual(self.control.recovery_clear_count, 1)

        events = self.feed(
            True,
            5,
            face_found=False,
            metrics_valid=False,
            intervention_valid=False,
        )

        self.assertEqual(self.control.last_window_result, "UNKNOWN")
        self.assertEqual(self.control.recovery_clear_count, 0)
        self.assertEqual(self.control.intervention_count, 1)
        self.assertFalse(
            any(e["type"] == "warning_action_requested" for e in events)
        )

    def test_ratio_uses_actual_valid_frames_not_fixed_fps(self):
        self.trigger()
        self.control.management_window_sec = 0.9
        self.deliver_warning()
        events = []
        for drowsy in [True] * 5 + [False] * 5:
            events.extend(self.feed(drowsy, 1))

        evaluated = [
            e for e in events if e["type"] == "management_window_evaluated"
        ][0]
        self.assertEqual(evaluated["valid_frames"], 10)
        self.assertEqual(evaluated["drowsy_ratio"], 0.5)
        self.assertEqual(evaluated["result"], "DROWSY")

    def test_user_speech_discards_window_and_blocks_counting(self):
        self.trigger()
        self.deliver_warning()
        self.feed(True, 3)
        self.control.user_speech_started("utterance-1")
        self.feed(True, 20)

        self.assertEqual(self.control.intervention_count, 1)
        self.assertIsNone(self.control.pending_action)
        self.assertEqual(
            self.control.snapshot()["window_policy"]["total_frames"], 0
        )

        self.control.user_speech_ended("utterance-1")
        events = self.feed(True, 5)
        self.assertTrue(
            any(e["type"] == "warning_action_requested" for e in events)
        )

    def test_assistant_playback_restarts_window_from_real_end(self):
        self.trigger()
        self.deliver_warning()
        self.feed(False, 3)
        self.control.assistant_playback_started("reply-1")
        self.feed(False, 10)
        self.assertEqual(self.control.recovery_clear_count, 0)

        self.control.assistant_playback_ended("reply-1")
        self.feed(False, 5)
        self.assertEqual(self.control.recovery_clear_count, 1)

    def test_overlapping_user_and_assistant_waits_for_later_end(self):
        self.trigger()
        self.deliver_warning()
        self.control.user_speech_started("u1")
        self.control.assistant_playback_started("a1")

        self.control.user_speech_ended("u1")
        self.assertTrue(self.control.conversation_active)
        self.assertIsNone(self.control.next_evaluation_at)

        self.clock.advance(0.2)
        self.control.assistant_playback_ended("a1")
        self.assertFalse(self.control.conversation_active)
        self.assertEqual(self.control.observation_window_start_at, self.clock())
        self.assertEqual(self.control.next_evaluation_at, self.clock() + 0.4)

    def test_trigger_during_conversation_waits_for_fresh_post_turn_window(self):
        self.control.user_speech_started("utterance-1")
        self.feed(True, 5)
        self.assertTrue(self.control.management_active)
        self.assertIsNone(self.control.pending_action)
        self.assertEqual(self.control.intervention_count, 0)

        self.control.user_speech_ended("utterance-1")
        events = self.feed(True, 5)
        self.assertTrue(
            any(e["type"] == "warning_action_requested" for e in events)
        )
        self.assertEqual(self.control.intervention_count, 0)

    def test_severe_event_can_interrupt_conversation_but_counts_on_start(self):
        self.trigger()
        self.deliver_warning()
        self.control.user_speech_started("utterance-1")

        events = self.feed(
            True,
            1,
            eye_closed_duration=3.2,
        )
        request = next(
            e for e in events if e["type"] == "warning_action_requested"
        )
        self.assertTrue(request["severe"])
        self.assertEqual(request["level"], 3)
        self.assertEqual(self.control.intervention_count, 1)

        self.start_warning()
        self.assertEqual(self.control.intervention_count, 2)

    def test_stale_previous_session_playback_is_ignored(self):
        self.trigger()
        old = dict(self.control.pending_action)
        self.deliver_warning()
        self.feed(False, 15)
        self.assertFalse(self.control.management_active)

        self.clock.advance(0.5)
        self.trigger()
        new_pending = dict(self.control.pending_action)
        stale = self.control.start_action(
            level=int(old["audio_level"]),
            warning_event_id=999,
            generation_id=int(old["generation_id"]),
            management_session_id=int(old["management_session_id"]),
            required_action=str(old["required_action"]),
            intervention_index=int(old["intervention_index"]),
        )
        self.assertEqual(stale, [])
        self.assertEqual(self.control.intervention_count, 0)
        self.assertEqual(self.control.pending_action, new_pending)

    def test_duplicate_detector_decision_is_counted_once(self):
        self.trigger()
        self.deliver_warning()
        for _ in range(20):
            self.control.update(
                status(True, _decision_monotonic_ns=123)
            )
            self.clock.advance(0.02)

        self.assertEqual(
            self.control.snapshot()["window_policy"]["total_frames"], 1
        )

    def test_user_denial_alone_does_not_finish_management(self):
        self.trigger()
        self.deliver_warning()
        self.control.user_speech_started("deny")
        self.control.user_speech_ended("deny")

        self.assertTrue(self.control.management_active)
        self.assertEqual(self.control.recovery_clear_count, 0)
        self.feed(False, 5)
        self.assertTrue(self.control.management_active)
        self.assertEqual(self.control.recovery_clear_count, 1)

    def test_lingering_perclos_does_not_keep_escalating(self):
        """PERCLOS is a 30s rolling ratio, so it stays above threshold long
        after the driver reopens their eyes. On 2026-08-06 that produced five
        extra warnings while the driver was alert and blocked recovery."""
        self.trigger()
        self.deliver_warning()
        self.assertEqual(self.control.intervention_count, 1)

        # Eyes open, no immediate signs, but PERCLOS and the detector flag are
        # still stuck high from the episode that just ended.
        # drowsy=True mimics the detector flag still being stuck on.
        recovered = {
            "perclos": 0.4,
            "eye_closed_duration": 0.0,
            "yawning": False,
            "nod_active": False,
            "looking_away": False,
            "occluded_head_drop": False,
        }
        events = self.feed(True, 5, **recovered)

        self.assertIsNone(self.control.pending_action)
        self.assertFalse(
            any(e["type"] == "warning_action_requested" for e in events)
        )
        self.assertEqual(self.control.last_window_result, "CLEAR")

    def test_lingering_perclos_still_allows_recovery(self):
        self.trigger()
        self.deliver_warning()

        recovered = {"perclos": 0.4, "eye_closed_duration": 0.0}
        for _ in range(3):
            self.feed(True, 5, **recovered)

        self.assertFalse(self.control.management_active)
        self.assertEqual(self.control.recovery_state, "RECOVERED")

    def test_immediate_signals_still_escalate(self):
        """Dropping PERCLOS must not make escalation impossible."""
        self.trigger()
        self.deliver_warning()

        events = self.feed(
            True, 5, perclos=0.0, eye_closed_duration=1.2
        )

        request = next(
            e for e in events if e["type"] == "warning_action_requested"
        )
        self.assertEqual(request["required_action"], "DIRECT_REMINDER")

    def test_detector_drowsy_mode_restores_legacy_escalation(self):
        self.control.escalation_evidence = "detector_drowsy"
        self.trigger()
        self.deliver_warning()

        recovered = {"perclos": 0.4, "eye_closed_duration": 0.0}
        events = self.feed(True, 5, **recovered)

        self.assertTrue(
            any(e["type"] == "warning_action_requested" for e in events)
        )

    def test_amber_alone_does_not_trigger(self):
        """The detector pins escalation_level high and never lowers it, so amber
        on its own would leave the trigger permanently satisfied."""
        self.assertEqual(
            self.control.trigger_evidence, "escalation_level_and_immediate"
        )

        events = self.feed(False, 8, escalation_level=3)

        self.assertFalse(self.control.management_active)
        self.assertIsNone(self.control.pending_action)
        self.assertFalse(
            any(e["type"] == "drowsiness_management_started" for e in events)
        )

    def test_amber_with_immediate_evidence_triggers(self):
        """Amber is necessary, a live drowsy sign makes it sufficient."""
        events = self.feed(
            False, 5, escalation_level=2, eye_closed_duration=0.9
        )

        self.assertTrue(self.control.management_active)
        pending = self.control.pending_action
        self.assertIsNotNone(pending)
        self.assertEqual(pending["reason"], "initial_trigger_m_of_n")
        self.assertTrue(
            any(e["type"] == "drowsiness_management_started" for e in events)
        )

    def test_recovery_is_not_undone_by_a_pinned_level(self):
        """2026-08-05: recovered at 13:12:35, reopened at 13:12:40 because the
        level stayed at 3. Recovery must survive the cooldown."""
        self.trigger()
        self.deliver_warning()
        for _ in range(3):
            self.feed(False, 5, perclos=0.4, eye_closed_duration=0.0)
        self.assertFalse(self.control.management_active)

        # Cooldown elapses while the level is still pinned but the driver is fine.
        self.clock.advance(self.control.reentry_cooldown_sec + 0.5)
        self.feed(False, 20, escalation_level=3, eye_closed_duration=0.0)

        self.assertFalse(self.control.management_active)

    def test_amber_can_reopen_when_the_driver_dozes_again(self):
        self.trigger()
        self.deliver_warning()
        for _ in range(3):
            self.feed(False, 5, perclos=0.4, eye_closed_duration=0.0)
        self.assertFalse(self.control.management_active)

        self.clock.advance(self.control.reentry_cooldown_sec + 0.5)
        self.feed(False, 5, escalation_level=3, eye_closed_duration=0.9)

        self.assertTrue(self.control.management_active)

    def test_trigger_fires_one_span_after_amber(self):
        """Deterministic: amber at t=0, warning requested at min_span."""
        start = self.clock.value
        fired_at = None
        for _ in range(12):
            _, events = self.control.update(
                status(False, escalation_level=1, eye_closed_duration=0.9)
            )
            if any(
                e["type"] == "drowsiness_management_started" for e in events
            ):
                fired_at = self.clock.value
                break
            self.clock.advance(0.1)

        self.assertIsNotNone(fired_at)
        elapsed = fired_at - start
        self.assertGreaterEqual(elapsed, self.control.debounce_min_span_sec)
        # No dead time beyond one sample interval past the span requirement.
        self.assertLess(
            elapsed, self.control.debounce_min_span_sec + 0.15
        )

    def test_frame_drowsy_mode_restores_legacy_behaviour(self):
        self.control.trigger_evidence = "frame_drowsy"

        self.feed(False, 8, escalation_level=2)

        self.assertFalse(self.control.management_active)
        self.assertIsNone(self.control.pending_action)

    def test_level_zero_never_triggers(self):
        self.feed(False, 8, escalation_level=0)

        self.assertFalse(self.control.management_active)

    def test_min_level_can_be_raised(self):
        self.control.trigger_evidence_min_level = 2

        self.feed(False, 8, escalation_level=1, eye_closed_duration=0.9)
        self.assertFalse(self.control.management_active)

        self.feed(False, 8, escalation_level=2, eye_closed_duration=0.9)
        self.assertTrue(self.control.management_active)

    def test_snapshot_exposes_trigger_progress(self):
        snap = self.control.snapshot()["initial_trigger"]

        self.assertEqual(snap["evidence"], "escalation_level_and_immediate")
        self.assertEqual(snap["evidence_min_level"], 1)
        self.assertEqual(snap["span_progress"], 0.0)

        self.feed(False, 3, escalation_level=1, eye_closed_duration=0.9)
        snap = self.control.snapshot()["initial_trigger"]
        self.assertGreater(snap["span_progress"], 0.0)
        self.assertLessEqual(snap["span_progress"], 1.0)

    def test_severe_disabled_never_takes_the_immediate_path(self):
        self.control.severe_enabled = False

        events = self.feed(True, 5, eye_closed_duration=5.0)

        self.assertTrue(self.control.management_active)
        self.assertFalse(
            any(
                e["type"] == "severe_drowsiness_detected"
                for e in events
            )
        )
        pending = self.control.pending_action
        self.assertIsNotNone(pending)
        self.assertFalse(pending["severe"])
        self.assertEqual(pending["reason"], "initial_trigger_m_of_n")
        # Without severe the audio level follows the ladder, not a fixed 3.
        self.assertEqual(pending["audio_level"], 1)
        self.assertTrue(self.control.snapshot()["severe_policy"]["enabled"] is False)

    def test_disabling_severe_keeps_the_drowsy_score_unchanged(self):
        sample = status(True, eye_closed_duration=1.5)

        self.control.severe_enabled = True
        _, enabled_score = self.control._frame_drowsy(sample, valid=True)
        self.control.severe_enabled = False
        _, disabled_score = self.control._frame_drowsy(sample, valid=True)

        self.assertEqual(enabled_score, disabled_score)

    def test_severe_disabled_still_escalates_through_windows(self):
        self.control.severe_enabled = False

        self.feed(True, 5, eye_closed_duration=5.0)
        self.start_warning()
        self.finish_warning()
        self.assertEqual(self.control.intervention_count, 1)

        self.feed(True, 5, eye_closed_duration=5.0)
        pending = self.control.pending_action
        self.assertIsNotNone(pending)
        self.assertFalse(pending["severe"])
        self.assertEqual(pending["required_action"], "DIRECT_REMINDER")
        self.assertEqual(pending["reason"], "four_second_window_drowsy")

    def escalate_once(self):
        """Drive one DROWSY window so the next intervention is requested."""
        events = self.feed(True, 5)
        self.assertIsNotNone(self.control.pending_action)
        return events

    def guidance_events(self, events):
        return [
            e for e in events if e["type"] == "rest_stop_guidance_started"
        ]

    def test_rest_stop_guidance_fires_on_third_intervention(self):
        self.control.rest_area_provider = lambda: {
            "available": True,
            "name": "장안휴게소",
            "eta_min": 7.0,
            "direction_confirmed": True,
        }

        first = self.trigger() + self.start_warning()
        self.assertEqual(self.control.intervention_count, 1)
        first += self.finish_warning()
        self.assertEqual(self.guidance_events(first), [])

        self.escalate_once()
        second = self.start_warning()
        self.assertEqual(self.control.intervention_count, 2)
        second += self.finish_warning()
        self.assertEqual(self.guidance_events(second), [])

        self.escalate_once()
        started = self.start_warning()
        self.assertEqual(self.control.intervention_count, 3)
        # Naver Map backgrounds the WebView, so nothing fires while speaking.
        self.assertEqual(self.guidance_events(started), [])
        third = self.finish_warning()

        guidance = self.guidance_events(third)
        self.assertEqual(len(guidance), 1)
        event = guidance[0]
        self.assertEqual(event["intervention_index"], 3)
        self.assertEqual(
            event["required_action"], "STRONG_REST_RECOMMENDATION"
        )
        self.assertEqual(
            event["guidance_id"],
            f"guidance-{self.control.management_session_id}-3",
        )
        self.assertEqual(event["rest_area"]["name"], "장안휴게소")
        self.assertEqual(event["rest_area"]["eta_min"], 7.0)
        self.assertTrue(event["rest_area"]["available"])

    def test_guidance_lifts_navigation_block_to_the_top_level(self):
        self.control.rest_area_provider = lambda: {
            "available": True,
            "name": "장안휴게소",
            "eta_min": 7.0,
            "navigation": {
                "allowed": True,
                "name": "장안휴게소",
                "latitude": 37.1,
                "longitude": 127.2,
            },
        }

        self.trigger()
        self.start_warning()
        self.finish_warning()
        for _ in range(2):
            self.escalate_once()
            self.start_warning()
            events = self.finish_warning()

        guidance = self.guidance_events(events)[0]
        self.assertTrue(guidance["navigation"]["allowed"])
        self.assertEqual(guidance["navigation"]["latitude"], 37.1)
        # Lifted, not duplicated: the app reads one place for the decision.
        self.assertNotIn("navigation", guidance["rest_area"])

    def test_guidance_without_navigation_block_defaults_to_blocked(self):
        self.control.rest_area_provider = lambda: {"available": True}

        self.trigger()
        self.start_warning()
        self.finish_warning()
        for _ in range(2):
            self.escalate_once()
            self.start_warning()
            events = self.finish_warning()

        guidance = self.guidance_events(events)[0]
        self.assertFalse(guidance["navigation"]["allowed"])
        self.assertEqual(
            guidance["navigation"]["blocked_reason"], "rest_area_missing"
        )
        self.assertNotIn("latitude", guidance["navigation"])

    def test_rest_stop_guidance_fires_once_per_session(self):
        self.control.rest_area_provider = lambda: {"available": False}

        self.trigger()
        self.start_warning()
        self.finish_warning()
        for _ in range(2):
            self.escalate_once()
            self.start_warning()
            self.finish_warning()
        self.assertEqual(self.control.intervention_count, 3)

        self.escalate_once()
        fourth = self.start_warning()
        self.assertEqual(self.control.intervention_count, 4)
        self.assertEqual(
            self.control.last_required_action, "REST_STOP_GUIDANCE"
        )
        self.assertEqual(self.guidance_events(fourth), [])

    def test_rest_area_provider_failure_does_not_block_warning(self):
        def boom():
            raise RuntimeError("추천 API 없음")

        self.control.rest_area_provider = boom

        self.trigger()
        self.start_warning()
        self.finish_warning()
        for _ in range(2):
            self.escalate_once()
            started = self.start_warning()
            events = self.finish_warning()

        self.assertEqual(self.control.intervention_count, 3)
        guidance = self.guidance_events(events)
        self.assertEqual(len(guidance), 1)
        self.assertFalse(guidance[0]["rest_area"]["available"])
        self.assertIn("RuntimeError", guidance[0]["rest_area"]["error"])
        self.assertTrue(
            any(e["type"] == "warning_action_started" for e in started)
        )


if __name__ == "__main__":
    unittest.main()
