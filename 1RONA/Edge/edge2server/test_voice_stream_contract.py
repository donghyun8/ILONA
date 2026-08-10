from __future__ import annotations

import copy
import os
import sys
import types
import unittest
import uuid


os.environ["VOICE_STREAM_COMMIT_SEQUENCE_MODE"] = "last_frame"

# capture.py imports the physical wake-word/VAD runtime.  This contract test
# exercises only the streaming state machine, so keep hardware/model imports
# out of the test process.
sys.modules["capture"] = types.SimpleNamespace(
    SAMPLE_RATE=16000,
    CHANNELS=1,
    CHUNK_MS=32,
    LISTEN_TIMEOUT_MS=6000,
    VAD_TRIM_PADDING_MS=96,
    SAVE_TURNS=False,
    SERVER_URL="",
    TURN_DIR=None,
    emit_event=lambda *_args, **_kwargs: True,
    save_turn=lambda *_args, **_kwargs: None,
    send_utterance=lambda *_args, **_kwargs: None,
    play_wav_bytes=lambda *_args, **_kwargs: None,
    main=lambda: None,
)
sys.modules["sounddevice"] = types.SimpleNamespace()

import capture_stream  # noqa: E402
from capture_ws import parse_ws_url  # noqa: E402
from voice_stream_client import VoiceStreamClient  # noqa: E402


class FakeGate:
    energy_floor = 0.0

    def classify(self, probability, _rms, *, active):
        del active
        return float(probability) >= 0.5

    def observe_background(self, _rms):
        return None

    def reset_probability(self):
        return None


class FakeTransport:
    def __init__(self):
        self.connected = True
        self.ready = True
        self.connection_epoch = 1
        self.intervention_request_supported = True
        self.session_id = uuid.uuid4().hex
        self.timeline = []

    def send_event(self, event):
        self.timeline.append(("event", copy.deepcopy(event)))
        return True

    def send_audio(self, **frame):
        self.timeline.append(("audio", copy.deepcopy(frame)))
        return True


class StreamingCaptureContractTest(unittest.TestCase):
    @staticmethod
    def _chunk(voiced: bool) -> bytes:
        sample = b"\x10\x00" if voiced else b"\x00\x00"
        return sample * 320

    def _capture(self):
        instance = capture_stream.StreamingCapture()
        instance.gate = FakeGate()
        instance.transport = FakeTransport()
        return instance

    def _feed(self, instance, voiced: bool, count: int):
        events = []
        for index in range(count):
            events.extend(
                instance.process_listen_chunk(
                    self._chunk(voiced),
                    vad_probability=1.0 if voiced else 0.0,
                    observed_ns=(index + 1) * 20_000_000,
                )
            )
        return events

    def test_endpoint_silence_is_not_transmitted_before_hard(self):
        capture = self._capture()
        self._feed(capture, True, 8)
        soft = self._feed(capture, False, 5)
        hard = self._feed(capture, False, 25)

        audio = [
            payload
            for kind, payload in capture.transport.timeline
            if kind == "audio"
        ]
        soft_event = next(
            payload
            for kind, payload in capture.transport.timeline
            if kind == "event" and payload.get("type") == "soft_endpoint"
        )
        hard_event = next(
            payload
            for kind, payload in capture.transport.timeline
            if kind == "event" and payload.get("type") == "hard_endpoint"
        )
        self.assertEqual([frame["sequence"] for frame in audio], list(range(8)))
        self.assertEqual(soft[-1]["type"], "soft_endpoint")
        self.assertEqual(hard[-1]["type"], "hard_endpoint")
        self.assertEqual(soft_event["commit_sequence"], 7)
        self.assertEqual(hard_event["commit_sequence"], 7)
        self.assertEqual(hard_event["sequence"], 7)

    def test_resume_event_precedes_continuous_new_generation_frames(self):
        capture = self._capture()
        self._feed(capture, True, 8)
        self._feed(capture, False, 5)
        resumed = self._feed(capture, True, 3)

        self.assertEqual(resumed[-1]["type"], "soft_endpoint_cancelled")
        timeline = capture.transport.timeline
        cancel_index = next(
            index
            for index, (kind, payload) in enumerate(timeline)
            if kind == "event"
            and payload.get("type") == "soft_endpoint_cancelled"
        )
        resumed_audio = [
            payload
            for kind, payload in timeline[cancel_index + 1 :]
            if kind == "audio"
        ]
        self.assertEqual(
            [frame["sequence"] for frame in resumed_audio],
            list(range(8, 16)),
        )
        self.assertTrue(
            all(frame["generation_id"] == 2 for frame in resumed_audio)
        )
        self.assertTrue(
            all(frame["audio_version"] == 1 for frame in resumed_audio)
        )

    def test_proactive_intervention_skips_pcm_input_and_tracks_reply(self):
        capture = self._capture()
        request_id = uuid.uuid4().hex

        result = capture.request_intervention(
            {
                "request_id": request_id,
                "action_generation_id": 7,
                "intervention_index": 2,
                "required_action": "DIRECT_REMINDER",
            }
        )

        self.assertTrue(result["ok"])
        events = [
            payload
            for kind, payload in capture.transport.timeline
            if kind == "event"
        ]
        request = events[-1]
        self.assertEqual(request["type"], "intervention_request")
        self.assertEqual(request["utterance_id"], request_id)
        self.assertEqual(request["generation_id"], 7)
        self.assertEqual(
            request["drowsiness_context"]["required_action"],
            "DIRECT_REMINDER",
        )
        with capture._pending_lock:
            pending = capture._pending_remote[request_id]
        self.assertEqual(pending["request_kind"], "intervention")
        self.assertEqual(pending["intervention_index"], 2)


class VoiceStreamClientContractTest(unittest.TestCase):
    def test_wss_url_uses_tls_and_default_https_port(self):
        self.assertEqual(
            parse_ws_url("wss://voice.example/ws/voice-stream"),
            ("voice.example", 443, "/ws/voice-stream", True),
        )

    def test_ws_url_remains_plain_tcp(self):
        self.assertEqual(
            parse_ws_url("ws://127.0.0.1:8000/ws/voice-stream"),
            ("127.0.0.1", 8000, "/ws/voice-stream", False),
        )

    def test_session_ready_must_match_client_session(self):
        events = []
        client = VoiceStreamClient("", on_event=events.append)
        client._connected.set()

        client._handle_server_event(
            {"type": "session_ready", "session_id": uuid.uuid4().hex}
        )
        self.assertFalse(client.ready)
        client._handle_server_event(
            {"type": "session_ready", "session_id": client.session_id}
        )
        self.assertTrue(client.ready)

    def test_session_ready_advertises_intervention_capability(self):
        client = VoiceStreamClient("")
        client._connected.set()

        client._handle_server_event(
            {
                "type": "session_ready",
                "session_id": client.session_id,
                "intervention_request_supported": True,
            }
        )

        self.assertTrue(client.intervention_request_supported)
        self.assertTrue(client.status()["intervention_request_supported"])

    def test_pcm_reply_is_forwarded_per_chunk_without_wav_buffering(self):
        starts = []
        chunks = []
        ends = []
        complete_wavs = []
        client = VoiceStreamClient(
            "",
            reply_audio_modes=("pcm_stream", "wav_complete"),
            on_reply=complete_wavs.append,
            on_reply_start=starts.append,
            on_reply_chunk=lambda pcm, metadata, sequence: chunks.append(
                (pcm, metadata, sequence)
            ),
            on_reply_end=ends.append,
        )
        client._connected.set()
        client._handle_server_event(
            {
                "type": "session_ready",
                "session_id": client.session_id,
                "selected_reply_audio_mode": "pcm_stream",
            }
        )
        utterance_id = uuid.uuid4().hex
        client._latest_versions[utterance_id] = (4, 2)
        client._handle_server_event(
            {
                "type": "reply_start",
                "utterance_id": utterance_id,
                "generation_id": 4,
                "audio_version": 2,
                "content_type": "audio/pcm",
                "sample_rate": 32000,
                "channels": 1,
                "sample_format": "s16le",
            }
        )
        client._handle_binary(b"\x01\x00" * 4)
        client._handle_binary(b"\x02\x00" * 3)
        client._handle_server_event(
            {
                "type": "reply_end",
                "utterance_id": utterance_id,
                "generation_id": 4,
                "audio_version": 2,
                "total_bytes": 14,
            }
        )

        self.assertEqual(len(starts), 1)
        self.assertEqual([item[2] for item in chunks], [0, 1])
        self.assertEqual([len(item[0]) for item in chunks], [8, 6])
        self.assertEqual(ends[0]["received_bytes"], 14)
        self.assertEqual(ends[0]["received_chunks"], 2)
        self.assertEqual(complete_wavs, [])

    def test_old_server_defaults_to_complete_wav(self):
        replies = []
        client = VoiceStreamClient(
            "",
            reply_audio_modes=("pcm_stream", "wav_complete"),
            on_reply=lambda wav, metadata: replies.append((wav, metadata)),
        )
        client._connected.set()
        client._handle_server_event(
            {"type": "session_ready", "session_id": client.session_id}
        )
        utterance_id = uuid.uuid4().hex
        client._latest_versions[utterance_id] = (1, 0)
        wav = b"RIFF\x04\x00\x00\x00WAVE"
        client._handle_server_event(
            {
                "type": "reply_start",
                "utterance_id": utterance_id,
                "generation_id": 1,
                "audio_version": 0,
                "bytes": len(wav),
            }
        )
        client._handle_binary(wav)
        client._handle_server_event(
            {
                "type": "reply_end",
                "utterance_id": utterance_id,
                "generation_id": 1,
                "audio_version": 0,
                "bytes": len(wav),
            }
        )

        self.assertEqual(client.selected_reply_audio_mode, "wav_complete")
        self.assertEqual(replies[0][0], wav)


if __name__ == "__main__":
    unittest.main()
