import tempfile
import unittest
from pathlib import Path

from src.orin.conversation import ConversationCoordinator


class FakeEdgeVoice:
    def __init__(self, status=None):
        self.listen_requests = 0
        self.listen_contexts = []
        self.wake_requests = 0
        self.wake_contexts = []
        self._status = status or {"running": True, "error": None}

    def status(self):
        return dict(self._status)

    def request_listen(self, *, drowsiness_context=None):
        self.listen_requests += 1
        self.listen_contexts.append(drowsiness_context)
        return True

    def resume_wake(self, *, drowsiness_context=None):
        self.wake_requests += 1
        self.wake_contexts.append(drowsiness_context)
        return True


class ConversationCoordinatorTest(unittest.TestCase):
    def test_sends_selected_drowsiness_context_on_each_turn(self):
        edge = FakeEdgeVoice()
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            coordinator = ConversationCoordinator(
                edge_voice=edge,
                event_sink=lambda event: events.append(event) or event,
                log_path=Path(temp_dir) / "turns.jsonl",
                drowsiness_context_provider=lambda: {
                    "accepted_level": 1,
                    "source": "live",
                },
            )
            coordinator.set_drowsiness_context(
                {
                    "accepted_level": 3,
                    "model_level": 3,
                    "source": "conversation_test_override",
                }
            )
            result = coordinator.start()

            self.assertTrue(result["ok"])
            self.assertEqual(
                edge.listen_contexts[0]["accepted_level"],
                3,
            )
            self.assertEqual(
                coordinator.status()["last_sent_drowsiness_context"][
                    "model_level"
                ],
                3,
            )
            self.assertTrue(
                any(
                    event.get("type")
                    == "conversation_drowsiness_context_sent"
                    for event in events
                )
            )
            coordinator.stop()

    def test_streaming_conversation_rejects_disconnected_server(self):
        edge = FakeEdgeVoice(
            {
                "running": True,
                "transport": "websocket_stream",
                "server_connected": False,
                "server_url": "ws://laptop/ws/voice-stream",
                "error": "timed out",
            }
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            coordinator = ConversationCoordinator(
                edge_voice=edge,
                event_sink=lambda event: event,
                log_path=Path(temp_dir) / "turns.jsonl",
            )

            result = coordinator.start()

        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "voice_server_disconnected")
        self.assertEqual(edge.listen_requests, 0)
        self.assertFalse(coordinator.status()["enabled"])

    def test_restarts_listen_once_after_each_reply(self):
        edge = FakeEdgeVoice()
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            coordinator = ConversationCoordinator(
                edge_voice=edge,
                event_sink=lambda event: events.append(event) or event,
                log_path=Path(temp_dir) / "turns.jsonl",
            )
            result = coordinator.start()
            self.assertTrue(result["ok"])
            self.assertEqual(edge.listen_requests, 1)
            self.assertEqual(coordinator.status()["turn_index"], 1)
            session_id = coordinator.status()["session_id"]
            self.assertTrue(
                coordinator.note_turn_completed(
                    {
                        "trace_id": "trace-42",
                        "phone_event_id": 42,
                        "conversation": {
                            "session_id": session_id,
                            "turn_index": 1,
                        },
                        "stages_ms": {},
                    }
                )
            )

            self.assertTrue(
                coordinator.reply_ended(event_id=42, interrupted=False)
            )
            self.assertEqual(edge.listen_requests, 2)
            self.assertEqual(coordinator.status()["turn_index"], 2)

            self.assertFalse(
                coordinator.reply_ended(event_id=42, interrupted=False)
            )
            self.assertEqual(edge.listen_requests, 2)
            self.assertEqual(coordinator.status()["turn_index"], 2)

            coordinator.stop()
            self.assertEqual(edge.wake_requests, 1)
            self.assertFalse(coordinator.status()["enabled"])

    def test_stale_previous_session_audio_cannot_advance_current_turn(self):
        edge = FakeEdgeVoice()
        with tempfile.TemporaryDirectory() as temp_dir:
            coordinator = ConversationCoordinator(
                edge_voice=edge,
                event_sink=lambda event: event,
                log_path=Path(temp_dir) / "turns.jsonl",
            )
            coordinator.start()
            current = coordinator.status()

            accepted = coordinator.note_turn_completed(
                {
                    "trace_id": "old-trace",
                    "phone_event_id": 99,
                    "conversation": {
                        "session_id": "previous-session",
                        "turn_index": 2,
                    },
                    "stages_ms": {},
                }
            )

            self.assertFalse(accepted)
            self.assertFalse(
                coordinator.reply_ended(event_id=99, interrupted=False)
            )
            self.assertEqual(
                coordinator.status()["session_id"],
                current["session_id"],
            )
            self.assertEqual(coordinator.status()["turn_index"], 1)
            self.assertEqual(edge.listen_requests, 1)
            coordinator.stop()

    def test_empty_transcript_reopens_listen_without_advancing_turn(self):
        edge = FakeEdgeVoice()
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            coordinator = ConversationCoordinator(
                edge_voice=edge,
                event_sink=lambda event: events.append(event) or event,
                log_path=Path(temp_dir) / "turns.jsonl",
            )
            coordinator.start()

            payload = coordinator.annotate_edge_event(
                {
                    "type": "turn_skipped",
                    "reason": "empty_transcript",
                }
            )
            with coordinator._lock:
                timer = coordinator._retry_timer
            self.assertIsNotNone(timer)
            timer.cancel()
            coordinator._run_retry(source="empty_transcript_retry")

            self.assertEqual(payload["conversation_turn_index"], 1)
            self.assertEqual(coordinator.status()["turn_index"], 1)
            self.assertEqual(edge.listen_requests, 2)
            self.assertTrue(
                any(
                    event.get("source") == "empty_transcript_retry"
                    for event in events
                )
            )
            coordinator.stop()

    def test_missing_phone_ack_retries_once_and_recovers_listen(self):
        edge = FakeEdgeVoice()
        events = []
        retry_calls = []
        with tempfile.TemporaryDirectory() as temp_dir:
            coordinator = ConversationCoordinator(
                edge_voice=edge,
                event_sink=lambda event: events.append(event) or event,
                log_path=Path(temp_dir) / "turns.jsonl",
            )
            coordinator.delivery_ack_timeout_sec = 60
            coordinator.start()
            status = coordinator.status()
            self.assertTrue(
                coordinator.expect_reply_delivery(
                    event_id=77,
                    session_id=status["session_id"],
                    turn_index=1,
                    retry=lambda: retry_calls.append(1) or True,
                )
            )
            with coordinator._lock:
                first_timer = coordinator._delivery_timer
            first_timer.cancel()

            coordinator._delivery_timeout(event_id=77, attempt=1)
            self.assertEqual(retry_calls, [1])
            with coordinator._lock:
                second_timer = coordinator._delivery_timer
            self.assertIsNotNone(second_timer)
            second_timer.cancel()

            coordinator._delivery_timeout(event_id=77, attempt=2)
            with coordinator._lock:
                listen_timer = coordinator._retry_timer
            self.assertIsNotNone(listen_timer)
            listen_timer.cancel()
            coordinator._run_retry(source="audio_delivery_failed_retry")

            self.assertEqual(edge.listen_requests, 2)
            self.assertTrue(
                any(
                    event.get("type") == "phone_audio_delivery_retried"
                    for event in events
                )
            )
            self.assertTrue(
                any(
                    event.get("type") == "phone_audio_delivery_failed"
                    for event in events
                )
            )
            coordinator.stop()

    def test_turn_log_is_written_with_session_and_turn(self):
        edge = FakeEdgeVoice()
        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "turns.jsonl"
            coordinator = ConversationCoordinator(
                edge_voice=edge,
                event_sink=lambda event: event,
                log_path=log_path,
            )
            coordinator.note_turn_completed(
                {
                    "trace_id": "trace-1",
                    "conversation": {
                        "session_id": "session-1",
                        "turn_index": 3,
                    },
                    "stages_ms": {
                        "last_voice_to_phone_play_start_ack": 1234.0
                    },
                }
            )
            self.assertIn('"session_id": "session-1"', log_path.read_text())
            self.assertIn('"turn_index": 3', log_path.read_text())


if __name__ == "__main__":
    unittest.main()
