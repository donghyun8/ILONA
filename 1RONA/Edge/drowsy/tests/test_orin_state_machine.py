from __future__ import annotations

import unittest

from src.orin.state_machine import ConfigurableStateMachine


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds: float):
        self.now += seconds


class StateMachineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 외부 패키지 없이 상태머신 핵심을 검증할 수 있는 최소 정책.
        cls.policy = {
            "initial_state": "LEVEL_0",
            "states": {
                "LEVEL_0": {
                    "transitions": [
                        {"to": "LEVEL_3", "when": {"risk_level_eq": 3}},
                        {"to": "LEVEL_2", "when": {"risk_level_eq": 2}},
                        {"to": "LEVEL_1", "when": {"risk_level_eq": 1}},
                    ],
                },
                "LEVEL_1": {
                    "on_enter": [
                        {"action": "local_alert", "alert_id": "mild"},
                        {"action": "voice_session", "enabled": True},
                    ],
                    "transitions": [
                        {"to": "LEVEL_3", "when": {"risk_level_eq": 3}},
                        {"to": "LEVEL_2", "when": {"risk_level_eq": 2}},
                        {"to": "LEVEL_0", "when": {"risk_level_eq": 0}},
                    ],
                },
                "LEVEL_2": {
                    "on_enter": [{"action": "local_alert", "alert_id": "strong"}],
                    "transitions": [
                        {"to": "LEVEL_3", "when": {"risk_level_eq": 3}},
                        {"to": "LEVEL_1", "when": {"risk_level_eq": 1}},
                        {"to": "LEVEL_0", "when": {"risk_level_eq": 0}},
                    ],
                },
                "LEVEL_3": {
                    "on_enter": [{"action": "local_alert", "alert_id": "urgent"}],
                    "transitions": [
                        {"to": "LEVEL_2", "when": {"risk_level_eq": 2}},
                        {"to": "LEVEL_1", "when": {"risk_level_eq": 1}},
                        {"to": "LEVEL_0", "when": {"risk_level_eq": 0}},
                    ],
                },
            },
        }

    def setUp(self):
        self.clock = FakeClock()
        self.actions = []
        self.machine = ConfigurableStateMachine(
            self.policy,
            lambda action, state, context: self.actions.append((action["action"], state)),
            clock=self.clock,
        )
        self.machine.start({"risk_level": 0})

    def update(self, level: int):
        return self.machine.update({"risk_level": level, "face_found": True, "is_driving": True})

    def test_level_changes_follow_model_output(self):
        self.update(1)
        self.assertEqual(self.machine.state, "LEVEL_1")
        self.update(2)
        self.assertEqual(self.machine.state, "LEVEL_2")
        self.update(3)
        self.assertEqual(self.machine.state, "LEVEL_3")
        self.update(0)
        self.assertEqual(self.machine.state, "LEVEL_0")

    def test_model_can_jump_directly_to_level_3(self):
        self.update(3)
        self.assertEqual(self.machine.state, "LEVEL_3")

    def test_actions_are_configuration_driven(self):
        self.update(1)
        self.assertIn(("local_alert", "LEVEL_1"), self.actions)
        self.assertIn(("voice_session", "LEVEL_1"), self.actions)


if __name__ == "__main__":
    unittest.main()
