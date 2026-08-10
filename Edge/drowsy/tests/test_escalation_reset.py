from __future__ import annotations

import unittest

from src.drowsy.temporal import EmaTracker


class EscalationResetTest(unittest.TestCase):
    """Recovery must put the detector back on the first-detection path.

    drowsy_ratio is a 60s-time-constant EMA and escalation_level only steps down
    through hysteresis, so a level raised once survives recovery. On 2026-08-05
    that left the trigger permanently satisfied: recovery at 13:12:35, reopened
    at 13:12:40 (exactly reentry_cooldown_sec later) on an alert driver.
    """

    def test_reset_clears_escalation_state(self):
        from src.drowsy.rule_based import RuleBasedDrowsinessDetector

        detector = RuleBasedDrowsinessDetector.__new__(
            RuleBasedDrowsinessDetector
        )
        detector._drowsy_ratio_tracker = EmaTracker(time_constant_sec=60.0)
        detector._last_drowsy_ratio = 0.42
        detector._last_escalation_level = 3
        detector._last_escalation_time = 100.0

        # Build the EMA up the way sustained drowsiness would.
        now = 0.0
        for _ in range(200):
            now += 0.1
            detector._drowsy_ratio_tracker.update(True, now=now)
        self.assertGreater(detector._drowsy_ratio_tracker._ema, 0.2)

        detector.reset_escalation(now=now)

        self.assertEqual(detector._last_escalation_level, 0)
        self.assertEqual(detector._last_drowsy_ratio, 0.0)
        self.assertEqual(detector._drowsy_ratio_tracker._ema, 0.0)
        self.assertEqual(detector._last_escalation_time, now)

    def test_rebuild_to_level1_costs_a_known_delay(self):
        """The cost of the reset is the same accumulation the first trigger paid.

        level1_up_ratio is 0.10 against a 60s time constant, so sustained
        drowsiness needs about 6.3s to raise the level again.
        """
        tracker = EmaTracker(time_constant_sec=60.0)
        now = 0.0
        tracker.update(True, now=now)  # seeds _last_time, stays at 0.0

        elapsed = None
        while now < 30.0:
            now += 0.1
            if tracker.update(True, now=now) >= 0.10:
                elapsed = now
                break

        self.assertIsNotNone(elapsed)
        self.assertGreater(elapsed, 5.5)
        self.assertLess(elapsed, 7.5)

    def test_reset_does_not_touch_frame_trackers(self):
        """Only the escalation history is cleared, not this frame's verdict."""
        from src.drowsy.rule_based import RuleBasedDrowsinessDetector

        detector = RuleBasedDrowsinessDetector.__new__(
            RuleBasedDrowsinessDetector
        )
        detector._drowsy_ratio_tracker = EmaTracker(time_constant_sec=60.0)
        detector._last_drowsy_ratio = 0.4
        detector._last_escalation_level = 2
        detector._last_escalation_time = 0.0
        detector._last_perclos = 0.35
        detector._last_eye_closed_duration = 1.4

        detector.reset_escalation(now=5.0)

        self.assertEqual(detector._last_perclos, 0.35)
        self.assertEqual(detector._last_eye_closed_duration, 1.4)


class RecoveryWiringTest(unittest.TestCase):
    def test_shared_state_exposes_the_reset_flag(self):
        from dashboard_server import SharedState

        shared = SharedState()
        self.assertFalse(shared.reset_escalation_event.is_set())
        shared.reset_escalation_event.set()
        self.assertTrue(shared.reset_escalation_event.is_set())

    def test_monitoring_loop_consumes_the_flag(self):
        """Source-level guard: the loop must clear the flag and call the reset."""
        from pathlib import Path

        source = (
            Path(__file__).resolve().parents[1] / "dashboard_server.py"
        ).read_text(encoding="utf-8")

        self.assertIn("shared.reset_escalation_event.is_set()", source)
        self.assertIn("shared.reset_escalation_event.clear()", source)
        self.assertIn("detector.reset_escalation(now)", source)

    def test_runtime_sets_the_flag_on_recovery(self):
        from pathlib import Path

        source = (
            Path(__file__).resolve().parents[1] / "orin_runtime.py"
        ).read_text(encoding="utf-8")

        self.assertIn('"drowsiness_management_finished"', source)
        self.assertIn("shared.reset_escalation_event.set()", source)


if __name__ == "__main__":
    unittest.main()
