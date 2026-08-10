from __future__ import annotations

import math
import unittest

from src.drowsy.temporal import EmaTracker


class EmaTrackerTest(unittest.TestCase):
    def test_first_active_sample_has_no_elapsed_exposure(self):
        tracker = EmaTracker(time_constant_sec=60.0)

        self.assertEqual(tracker.update(True, now=100.0), 0.0)

    def test_active_state_accumulates_using_elapsed_time(self):
        tracker = EmaTracker(time_constant_sec=10.0)
        tracker.update(True, now=100.0)

        value = tracker.update(True, now=110.0)

        self.assertAlmostEqual(value, 1.0 - math.exp(-1.0), places=6)

    def test_inactive_state_decays_existing_risk(self):
        tracker = EmaTracker(time_constant_sec=10.0)
        tracker.update(True, now=100.0)
        peak = tracker.update(True, now=110.0)

        value = tracker.update(False, now=120.0)

        self.assertAlmostEqual(value, peak * math.exp(-1.0), places=6)


if __name__ == "__main__":
    unittest.main()
