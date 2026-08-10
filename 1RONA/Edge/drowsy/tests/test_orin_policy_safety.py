from __future__ import annotations

import unittest
from pathlib import Path

import yaml


class OrinPolicySafetyTest(unittest.TestCase):
    def test_management_uses_four_second_gray_zone_windows(self):
        policy_path = (
            Path(__file__).resolve().parents[1] / "config" / "orin_mvp.yaml"
        )
        config = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
        control = config["intervention_control"]

        self.assertEqual(control["debounce_window_sec"], 2.0)
        self.assertEqual(control["debounce_min_span_sec"], 1.5)
        self.assertEqual(control["management_window_sec"], 4.0)
        self.assertEqual(control["management_min_valid_ratio"], 0.70)
        self.assertEqual(control["management_drowsy_ratio"], 0.50)
        self.assertEqual(control["management_clear_ratio"], 0.15)
        self.assertEqual(control["recovery_required_clear_windows"], 3)
        self.assertNotIn("risk_streak", control)

    def test_policy_has_management_states_not_risk_levels(self):
        policy_path = (
            Path(__file__).resolve().parents[1] / "config" / "orin_mvp.yaml"
        )
        config = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
        states = config["policy"]["states"]

        self.assertEqual(set(states), {"MONITORING", "DROWSINESS_MANAGEMENT"})
        self.assertFalse(any(name.startswith("LEVEL_") for name in states))

    def test_level_entry_does_not_directly_play_warning(self):
        policy_path = (
            Path(__file__).resolve().parents[1] / "config" / "orin_mvp.yaml"
        )
        config = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
        for state_name, state in config["policy"]["states"].items():
            actions = [
                action.get("action")
                for action in state.get("on_enter", [])
            ]
            self.assertNotIn(
                "local_alert",
                actions,
                f"{state_name} downward entry would replay a warning",
            )
            self.assertNotIn(
                "voice_session",
                actions,
                f"{state_name} bypasses the single voice coordinator",
            )


if __name__ == "__main__":
    unittest.main()
