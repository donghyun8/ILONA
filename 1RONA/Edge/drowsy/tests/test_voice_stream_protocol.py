from __future__ import annotations

import asyncio
import sys
import unittest
import uuid
from pathlib import Path


from _paths import EDGE_VOICE_ROOT

# 절대경로를 박으면 다른 머신에서 import 가 깨져 모듈 전체가 error 로 잡힌다
# (skip 이 아니라 실패다). 그래서 해석은 _paths 에 모아 두고 여기서는 가드만 한다.
EDGE_ROOT = EDGE_VOICE_ROOT
if not (EDGE_ROOT / "voice_stream_protocol.py").is_file():
    raise unittest.SkipTest(
        f"edge2server 를 찾지 못했다 ({EDGE_ROOT}). "
        "ILONA_EDGE_VOICE_ROOT 로 경로를 지정하면 이 테스트가 돈다."
    )
if str(EDGE_ROOT) not in sys.path:
    sys.path.insert(0, str(EDGE_ROOT))

from voice_stream_protocol import (  # noqa: E402
    AdaptiveSpeechGate,
    EndpointConfig,
    EndpointTracker,
    decode_audio_frame,
    endpoint_commit_sequence,
    encode_audio_frame,
)
import voice_stream_gateway as gateway  # noqa: E402


class EndpointTrackerTest(unittest.TestCase):
    def setUp(self):
        self.tracker = EndpointTracker(
            EndpointConfig(
                chunk_ms=20,
                soft_silence_ms=100,
                hard_silence_ms=600,
                start_voiced_chunks=8,
                resume_voiced_chunks=3,
                max_utterance_ms=15000,
            )
        )

    def start(self):
        events = []
        for _ in range(8):
            events.extend(self.tracker.process(True))
        self.assertEqual(events[-1]["type"], "utterance_started")
        return events[-1]

    def test_binary_frame_preserves_all_ids_and_pcm(self):
        session_id = uuid.uuid4().hex
        utterance_id = uuid.uuid4().hex
        encoded = encode_audio_frame(
            session_id=session_id,
            utterance_id=utterance_id,
            generation_id=7,
            audio_version=3,
            sequence=91,
            captured_monotonic_ns=123456789,
            pcm=b"\x01\x02\x03\x04",
        )

        decoded = decode_audio_frame(encoded)

        self.assertEqual(decoded["session_id"], session_id)
        self.assertEqual(decoded["utterance_id"], utterance_id)
        self.assertEqual(decoded["generation_id"], 7)
        self.assertEqual(decoded["audio_version"], 3)
        self.assertEqual(decoded["sequence"], 91)
        self.assertEqual(decoded["pcm"], b"\x01\x02\x03\x04")

    def test_soft_is_not_final_and_hard_commits_at_six_hundred_ms(self):
        started = self.start()
        for _ in range(4):
            self.assertEqual(self.tracker.process(False), [])

        soft = self.tracker.process(False)

        self.assertEqual(soft[0]["type"], "soft_endpoint")
        self.assertEqual(soft[0]["target_silence_ms"], 100)
        self.assertEqual(soft[0]["actual_silence_ms"], 100)
        self.assertTrue(self.tracker.triggered)
        self.assertEqual(self.tracker.utterance_id, started["utterance_id"])

        for _ in range(24):
            self.assertEqual(self.tracker.process(False), [])
        hard = self.tracker.process(False)

        self.assertEqual(hard[0]["type"], "hard_endpoint")
        self.assertEqual(hard[0]["actual_silence_ms"], 600)
        self.assertFalse(self.tracker.triggered)

    def test_speech_before_hard_endpoint_keeps_same_utterance(self):
        started = self.start()
        old_generation = started["generation_id"]
        for _ in range(5):
            self.tracker.process(False)
        # 24 more silent chunks puts the gap at 580 ms, still below hard.
        for _ in range(24):
            self.tracker.process(False)

        self.assertEqual(self.tracker.process(True), [])
        self.assertEqual(self.tracker.process(True), [])
        resumed = self.tracker.process(True)

        self.assertEqual(resumed[0]["type"], "soft_endpoint_cancelled")
        self.assertEqual(
            resumed[0]["utterance_id"], started["utterance_id"]
        )
        self.assertGreater(resumed[0]["generation_id"], old_generation)
        self.assertEqual(resumed[0]["audio_version"], 1)
        self.assertTrue(self.tracker.triggered)

    def test_single_noisy_frame_does_not_cancel_soft_endpoint(self):
        self.start()
        for _ in range(5):
            self.tracker.process(False)
        self.assertEqual(self.tracker.process(True), [])
        self.assertTrue(self.tracker.soft_active)

        hard = []
        while not hard:
            hard = self.tracker.process(False)

        self.assertEqual(hard[0]["type"], "hard_endpoint")

    def test_adaptive_gate_rejects_background_at_learned_energy(self):
        gate = AdaptiveSpeechGate(
            start_probability=0.65,
            continue_probability=0.50,
            min_rms=0.006,
            noise_ratio=1.35,
        )
        for _ in range(100):
            gate.observe_background(0.02)

        background = [
            gate.classify(0.95, 0.02, active=False) for _ in range(8)
        ]
        speech = [
            gate.classify(0.95, 0.05, active=False) for _ in range(8)
        ]

        self.assertFalse(any(background))
        self.assertTrue(any(speech))

    def test_last_frame_commit_matches_latest_transmitted_sequence(self):
        self.assertEqual(
            endpoint_commit_sequence(
                mode="last_frame",
                observed_sequence=42,
                last_voiced_sequence=12,
                trim_padding_chunks=5,
            ),
            42,
        )

    def test_trimmed_commit_preserves_old_gateway_snapshot(self):
        self.assertEqual(
            endpoint_commit_sequence(
                mode="trimmed",
                observed_sequence=42,
                last_voiced_sequence=12,
                trim_padding_chunks=5,
            ),
            17,
        )


class FakeWebSocket:
    def __init__(self):
        self.messages = []

    async def send_json(self, payload):
        self.messages.append(("json", payload))

    async def send_bytes(self, payload):
        self.messages.append(("bytes", bytes(payload)))


class GatewaySpeculationTest(unittest.IsolatedAsyncioTestCase):
    async def test_soft_result_is_held_until_hard_commit(self):
        old_echo = gateway.ECHO_MODE
        gateway.ECHO_MODE = True
        try:
            websocket = FakeWebSocket()
            connection = gateway.GatewayConnection(websocket)
            session_id = uuid.uuid4().hex
            utterance_id = uuid.uuid4().hex
            await connection.handle_control(
                {
                    "type": "session_start",
                    "session_id": session_id,
                    "sample_rate": 16000,
                    "channels": 1,
                    "sample_format": "s16le",
                    "frame_ms": 32,
                }
            )
            await connection.handle_control(
                {
                    "type": "utterance_started",
                    "session_id": session_id,
                    "utterance_id": utterance_id,
                    "generation_id": 1,
                    "audio_version": 0,
                }
            )
            for sequence in range(10):
                await connection.handle_audio(
                    encode_audio_frame(
                        session_id=session_id,
                        utterance_id=utterance_id,
                        generation_id=1,
                        audio_version=0,
                        sequence=sequence,
                        captured_monotonic_ns=sequence,
                        pcm=b"\x01\x00" * 512,
                    )
                )
            endpoint = {
                "session_id": session_id,
                "utterance_id": utterance_id,
                "generation_id": 1,
                "audio_version": 0,
                "commit_sequence": 9,
                "actual_silence_ms": 128,
            }
            await connection.handle_control(
                {"type": "soft_endpoint", **endpoint}
            )
            task = connection.utterances[utterance_id].processing_task
            await task

            types_before_hard = [
                payload.get("type")
                for kind, payload in websocket.messages
                if kind == "json"
            ]
            self.assertIn("speculative_result_ready", types_before_hard)
            self.assertNotIn("reply_start", types_before_hard)

            await connection.handle_control(
                {
                    "type": "hard_endpoint",
                    **endpoint,
                    "actual_silence_ms": 608,
                }
            )
            await asyncio.sleep(0)

            types_after_hard = [
                payload.get("type")
                for kind, payload in websocket.messages
                if kind == "json"
            ]
            self.assertIn("utterance_committed", types_after_hard)
            self.assertIn("reply_start", types_after_hard)
            self.assertIn("reply_end", types_after_hard)
            self.assertTrue(
                any(kind == "bytes" for kind, _payload in websocket.messages)
            )
        finally:
            gateway.ECHO_MODE = old_echo

    async def test_resumed_speech_discards_old_generation(self):
        old_echo = gateway.ECHO_MODE
        gateway.ECHO_MODE = True
        try:
            websocket = FakeWebSocket()
            connection = gateway.GatewayConnection(websocket)
            session_id = uuid.uuid4().hex
            utterance_id = uuid.uuid4().hex
            await connection.handle_control(
                {
                    "type": "session_start",
                    "session_id": session_id,
                    "sample_rate": 16000,
                    "channels": 1,
                    "sample_format": "s16le",
                    "frame_ms": 20,
                }
            )
            await connection.handle_control(
                {
                    "type": "utterance_started",
                    "utterance_id": utterance_id,
                    "generation_id": 1,
                    "audio_version": 0,
                }
            )
            for sequence in range(12):
                await connection.handle_audio(
                    encode_audio_frame(
                        session_id=session_id,
                        utterance_id=utterance_id,
                        generation_id=1,
                        audio_version=0,
                        sequence=sequence,
                        captured_monotonic_ns=sequence,
                        pcm=b"\x02\x00" * 320,
                    )
                )
            await connection.handle_control(
                {
                    "type": "soft_endpoint",
                    "utterance_id": utterance_id,
                    "generation_id": 1,
                    "audio_version": 0,
                    "commit_sequence": 11,
                    "actual_silence_ms": 100,
                }
            )
            old_task = connection.utterances[
                utterance_id
            ].processing_task
            await connection.handle_control(
                {
                    "type": "soft_endpoint_cancelled",
                    "utterance_id": utterance_id,
                    "generation_id": 2,
                    "audio_version": 1,
                    "cancelled_generation_id": 1,
                    "cancelled_audio_version": 0,
                }
            )
            await asyncio.sleep(0)
            self.assertTrue(old_task.cancelled() or old_task.done())

            for sequence in range(12, 20):
                await connection.handle_audio(
                    encode_audio_frame(
                        session_id=session_id,
                        utterance_id=utterance_id,
                        generation_id=2,
                        audio_version=1,
                        sequence=sequence,
                        captured_monotonic_ns=sequence,
                        pcm=b"\x03\x00" * 320,
                    )
                )
            endpoint = {
                "utterance_id": utterance_id,
                "generation_id": 2,
                "audio_version": 1,
                "commit_sequence": 19,
            }
            await connection.handle_control(
                {
                    "type": "soft_endpoint",
                    **endpoint,
                    "actual_silence_ms": 100,
                }
            )
            new_task = connection.utterances[
                utterance_id
            ].processing_task
            await connection.handle_control(
                {
                    "type": "hard_endpoint",
                    **endpoint,
                    "actual_silence_ms": 600,
                }
            )
            await new_task

            reply_starts = [
                payload
                for kind, payload in websocket.messages
                if kind == "json" and payload.get("type") == "reply_start"
            ]
            self.assertEqual(len(reply_starts), 1)
            self.assertEqual(reply_starts[0]["generation_id"], 2)
            self.assertEqual(reply_starts[0]["audio_version"], 1)
        finally:
            gateway.ECHO_MODE = old_echo

    async def test_missing_pcm_frame_is_rejected(self):
        websocket = FakeWebSocket()
        connection = gateway.GatewayConnection(websocket)
        session_id = uuid.uuid4().hex
        utterance_id = uuid.uuid4().hex
        await connection.handle_control(
            {
                "type": "session_start",
                "session_id": session_id,
                "sample_rate": 16000,
                "channels": 1,
                "sample_format": "s16le",
                "frame_ms": 20,
            }
        )
        await connection.handle_control(
            {
                "type": "utterance_started",
                "utterance_id": utterance_id,
                "generation_id": 1,
                "audio_version": 0,
            }
        )
        for sequence in (0, 2):
            await connection.handle_audio(
                encode_audio_frame(
                    session_id=session_id,
                    utterance_id=utterance_id,
                    generation_id=1,
                    audio_version=0,
                    sequence=sequence,
                    captured_monotonic_ns=sequence,
                    pcm=b"\x04\x00" * 320,
                )
            )

        await connection.handle_control(
            {
                "type": "hard_endpoint",
                "utterance_id": utterance_id,
                "generation_id": 1,
                "audio_version": 0,
                "commit_sequence": 2,
                "actual_silence_ms": 600,
            }
        )

        errors = [
            payload
            for kind, payload in websocket.messages
            if kind == "json" and payload.get("type") == "error"
        ]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["stage"], "audio_integrity")
        self.assertIn("missing 1 PCM frames", errors[0]["message"])
        self.assertNotIn(utterance_id, connection.utterances)


if __name__ == "__main__":
    unittest.main()
