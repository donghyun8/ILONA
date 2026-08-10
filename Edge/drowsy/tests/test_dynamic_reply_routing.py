from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "orin_runtime.py"


def _module() -> ast.Module:
    return ast.parse(RUNTIME.read_text(encoding="utf-8"))


def _literal(name: str):
    """Read a module-level literal without importing the runtime.

    Unwraps frozenset(...)/set(...) so the constant can stay immutable in the
    source while still being readable here.
    """
    for node in _module().body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ):
            continue
        value = node.value
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id in {"frozenset", "set"}
            and len(value.args) == 1
        ):
            value = value.args[0]
        return ast.literal_eval(value)
    raise AssertionError(f"{name}을 orin_runtime.py에서 찾지 못했습니다.")


class DynamicReplyRoutingTest(unittest.TestCase):
    """A rest_stop_alert reply is a warning, so it must route as one.

    Regression: the reply played on the phone but was tagged
    kind="voice_reply", so dynamic_playback_started() never ran, the delivery
    ACK never cancelled the fallback timer, and level3.wav was queued on top of
    the already-playing server sentence after dynamic_playback_start_timeout.
    """

    def test_dynamic_kinds_cover_both_warning_contracts(self):
        kinds = set(_literal("_DYNAMIC_REQUEST_KINDS"))

        self.assertIn("intervention", kinds)
        self.assertIn("rest_stop_alert", kinds)

    def test_conversation_turns_are_not_treated_as_warnings(self):
        kinds = set(_literal("_DYNAMIC_REQUEST_KINDS"))

        self.assertNotIn("voice_turn", kinds)

    def test_routing_uses_the_shared_set_not_a_single_kind(self):
        """Both reply paths (PCM stream and complete WAV) must use the set."""
        source = RUNTIME.read_text(encoding="utf-8")

        self.assertNotIn('request_kind == "intervention"', source)
        self.assertEqual(
            source.count("request_kind in _DYNAMIC_REQUEST_KINDS"),
            2,
        )

    def test_fallback_text_exists_for_every_escalation_action(self):
        """A failed warning must always have something safe to speak."""
        fallback = _literal("_FALLBACK_WARNING_TEXT")

        for action in (
            "INITIAL_ALERT",
            "DIRECT_REMINDER",
            "STRONG_REST_RECOMMENDATION",
            "REST_STOP_GUIDANCE",
        ):
            self.assertIn(action, fallback)
            self.assertTrue(str(fallback[action]).strip())


if __name__ == "__main__":
    unittest.main()
