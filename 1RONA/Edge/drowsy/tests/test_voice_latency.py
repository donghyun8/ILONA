import tempfile
import unittest
from pathlib import Path

from src.orin.voice_latency import VoiceLatencyTracker


class VoiceLatencyTrackerTest(unittest.TestCase):
    def test_uses_last_voice_reference_for_first_response_and_playback(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            tracker = VoiceLatencyTracker(Path(temp_dir) / "latency.jsonl")
            tracker.note_edge_event(
                {
                    "trace_id": "turn-1",
                    "utterance_end_monotonic_ns": 1_000_000_000,
                    "vad_end_confirmation_ms": 450.0,
                    "end_to_request_start_ms": 460.0,
                    "http_ttfb_ms": 3_500.0,
                    "end_to_server_response_ms": 3_550.0,
                }
            )
            tracker.phone_queued(
                7,
                {"trace_id": "turn-1"},
                now_ns=4_570_000_000,
            )
            record = tracker.phone_stage(
                7,
                "phone_play_started",
                now_ns=4_700_000_000,
            )

            self.assertIsNotNone(record)
            stages = record["stages_ms"]
            self.assertEqual(stages["vad_end_confirmation"], 450.0)
            self.assertEqual(stages["last_voice_to_first_response"], 3_960.0)
            self.assertEqual(
                stages["last_voice_to_phone_play_start_ack"],
                3_700.0,
            )

    def test_streaming_server_timing_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            tracker = VoiceLatencyTracker(Path(temp_dir) / "latency.jsonl")
            tracker.note_edge_event(
                {
                    "trace_id": "stream-turn-1",
                    "utterance_end_monotonic_ns": 1_000_000_000,
                    "end_to_server_response_ms": 1_950.0,
                    "hard_endpoint_to_stt_final_ms": 45.0,
                    "hard_endpoint_to_reply_ms": 1_300.0,
                    "last_pcm_to_reply_ms": 1_915.0,
                    "server_timing": {
                        "hard_endpoint_to_stt_final": 45.0,
                        "hard_endpoint_to_reply": 1_300.0,
                        "last_pcm_to_reply": 1_915.0,
                    },
                }
            )
            tracker.phone_queued(
                8,
                {"trace_id": "stream-turn-1"},
                now_ns=3_000_000_000,
            )
            record = tracker.phone_stage(
                8,
                "phone_play_started",
                now_ns=3_100_000_000,
            )

            self.assertIsNotNone(record)
            stages = record["stages_ms"]
            self.assertEqual(
                stages["server_hard_endpoint_to_stt_final"], 45.0
            )
            self.assertEqual(
                stages["server_hard_endpoint_to_reply"], 1_300.0
            )
            self.assertEqual(
                stages["server_last_pcm_to_reply"], 1_915.0
            )
            self.assertEqual(
                stages["last_voice_to_first_response"], 1_915.0
            )


if __name__ == "__main__":
    unittest.main()
