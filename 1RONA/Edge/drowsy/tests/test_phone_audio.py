from __future__ import annotations

import unittest

from src.orin.phone_audio import PhoneAudioHub


class PhoneAudioHubTest(unittest.TestCase):
    def test_latest_voice_reply_declares_supersession(self):
        hub = PhoneAudioHub()

        first = hub.publish(
            b"first",
            event_id=1,
            kind="voice_reply",
            interrupt=True,
            queue_policy="replace_same_kind",
            conversation_session_id="session-1",
            conversation_turn_index=1,
        )
        second = hub.publish(
            b"second",
            event_id=2,
            kind="voice_reply",
            interrupt=True,
            queue_policy="replace_same_kind",
            conversation_session_id="session-1",
            conversation_turn_index=2,
        )

        self.assertTrue(second["interrupt"])
        self.assertEqual(second["queue_policy"], "replace_same_kind")
        self.assertEqual(second["supersedes_reply_id"], first["reply_id"])
        self.assertEqual(second["conversation_session_id"], "session-1")
        self.assertEqual(second["conversation_turn_index"], 2)
        self.assertEqual(second["delivery_attempt"], 1)

    def test_replace_policy_only_drops_same_kind(self):
        incoming = {
            "kind": "voice_reply",
            "queue_policy": "replace_same_kind",
        }

        self.assertTrue(
            PhoneAudioHub.replaces_pending(
                {"kind": "voice_reply"},
                incoming,
            )
        )
        self.assertFalse(
            PhoneAudioHub.replaces_pending(
                {"kind": "level1_warning"},
                incoming,
            )
        )

    def test_warning_defaults_remain_fifo_compatible(self):
        hub = PhoneAudioHub()
        warning = hub.publish(
            b"warning",
            event_id=3,
            kind="level1_warning",
            priority=101,
            interrupt=True,
        )

        self.assertEqual(warning["queue_policy"], "fifo")
        self.assertIsNone(warning["supersedes_reply_id"])
        self.assertTrue(warning["interrupt"])


if __name__ == "__main__":
    unittest.main()
