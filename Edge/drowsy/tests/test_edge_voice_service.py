from __future__ import annotations

import unittest

from src.orin.edge_voice_service import (
    normalize_voice_server_url,
    normalize_voice_ws_url,
)


class VoiceServerUrlTest(unittest.TestCase):
    def test_base_url_uses_rest_voice_endpoint(self):
        self.assertEqual(
            normalize_voice_server_url("http://70.12.246.24:8000", "/voice"),
            "http://70.12.246.24:8000/voice",
        )

    def test_explicit_voice_path_is_preserved(self):
        self.assertEqual(
            normalize_voice_server_url(
                "http://70.12.246.24:8000/voice", "/voice"
            ),
            "http://70.12.246.24:8000/voice",
        )

    def test_http_voice_url_becomes_streaming_websocket(self):
        self.assertEqual(
            normalize_voice_ws_url(
                "http://70.12.246.24:8000/voice",
                "/ws/voice-stream",
            ),
            "ws://70.12.246.24:8000/ws/voice-stream",
        )

    def test_explicit_streaming_path_is_preserved(self):
        self.assertEqual(
            normalize_voice_ws_url(
                "ws://70.12.246.24:8000/ws/custom",
                "/ws/voice-stream",
            ),
            "ws://70.12.246.24:8000/ws/custom",
        )


if __name__ == "__main__":
    unittest.main()
