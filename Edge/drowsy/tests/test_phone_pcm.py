from __future__ import annotations

import unittest

from src.orin.phone_pcm import PhonePcmStreamHub


class PhonePcmStreamHubTest(unittest.TestCase):
    @staticmethod
    def metadata(stream_id: str = "stream-1") -> dict:
        return {
            "stream_id": stream_id,
            "utterance_id": "utterance-1",
            "generation_id": 3,
            "audio_version": 2,
            "sample_rate": 32000,
            "channels": 1,
            "sample_format": "s16le",
            "event_id": 10,
        }

    def test_ordered_chunks_are_published_without_complete_wav(self):
        hub = PhonePcmStreamHub()
        events = []
        hub.subscribe(
            lambda kind, metadata, pcm: events.append(
                (kind, metadata, pcm)
            )
        )

        hub.start(self.metadata())
        hub.chunk(
            b"\x01\x00" * 4,
            stream_id="stream-1",
            utterance_id="utterance-1",
            generation_id=3,
            audio_version=2,
            sequence=0,
        )
        ended = hub.end(
            {
                **self.metadata(),
                "total_bytes": 8,
                "total_chunks": 1,
            }
        )

        self.assertEqual([event[0] for event in events], ["start", "chunk", "end"])
        self.assertEqual(events[1][2], b"\x01\x00" * 4)
        self.assertEqual(ended["total_bytes"], 8)
        self.assertEqual(ended["total_chunks"], 1)
        self.assertIsNone(hub.status()["active"])

    def test_sequence_gap_cancels_only_when_caller_requests_it(self):
        hub = PhonePcmStreamHub()
        hub.start(self.metadata())

        with self.assertRaisesRegex(ValueError, "sequence mismatch"):
            hub.chunk(
                b"\x01\x00",
                stream_id="stream-1",
                utterance_id="utterance-1",
                generation_id=3,
                audio_version=2,
                sequence=1,
            )

        cancelled = hub.cancel("integrity_error")
        self.assertEqual(cancelled["reason"], "integrity_error")
        self.assertIsNone(hub.status()["active"])

    def test_new_stream_preempts_previous_stream(self):
        hub = PhonePcmStreamHub()
        events = []
        hub.subscribe(
            lambda kind, metadata, pcm: events.append(
                (kind, metadata.get("stream_id"), metadata.get("reason"))
            )
        )
        hub.start(self.metadata("old"))
        hub.start(
            {
                **self.metadata("new"),
                "utterance_id": "utterance-2",
            }
        )

        self.assertEqual(
            events,
            [
                ("start", "old", None),
                ("cancel", "old", "superseded_by_new_stream"),
                ("start", "new", None),
            ],
        )


if __name__ == "__main__":
    unittest.main()
