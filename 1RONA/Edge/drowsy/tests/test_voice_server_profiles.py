from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
START_SCRIPT = PROJECT_ROOT / "start_drowsy_phone_test.sh"


class VoiceServerProfileTest(unittest.TestCase):
    def _run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        for name in (
            "ILONA_VOICE_PROFILE",
            "ILONA_VOICE_TRANSPORT",
            "ILONA_VOICE_URL",
            "ILONA_EDGE_VOICE_WS_URL",
            "ILONA_EDGE_VOICE_SERVER_URL",
            "ILONA_LOCATION_POST_URL",
            "ILONA_REST_RECOMMENDATIONS_URL",
            "ILONA_LOCATION_FORWARD_INTERVAL_SEC",
            "ILONA_LOCATION_PHONE_INTERVAL_SEC",
            "ILONA_LOCATION_WINDOW_SEC",
            "ILONA_REST_RECOMMENDATION_INTERVAL_SEC",
            "ILONA_HTTPS_ENABLED",
            "ILONA_HTTPS_PORT",
            "ILONA_HTTPS_PUBLIC_HOST",
            "GPU_SERVER_URL",
        ):
            env.pop(name, None)
        return subprocess.run(
            [str(START_SCRIPT), *arguments, "--dry-run"],
            cwd=PROJECT_ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )

    @staticmethod
    def _values(output: str) -> dict[str, str]:
        return dict(
            line.split("=", 1)
            for line in output.splitlines()
            if "=" in line
        )

    def test_noninteractive_default_preserves_existing_stream_server(self):
        completed = self._run()

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            self._values(completed.stdout),
            {
                "profile": "existing",
                "transport": "stream",
                "server_url": (
                    "ws://70.12.246.24:8000/ws/voice-stream"
                ),
                "commit_sequence_mode": "trimmed",
                "location_post_url": (
                    "http://i15A403.p.ssafy.io:8080"
                    "/api/v1/driving/location"
                ),
                "location_forward_interval_sec": "1",
                "location_phone_interval_sec": "1",
                "location_sim_route": "approach",
                "location_window_sec": "15",
                "rest_recommendations_url": (
                    "http://i15A403.p.ssafy.io:8080"
                    "/api/v1/driving/recommendations"
                ),
                "rest_recommendation_interval_sec": "5",
                "pcm_reply_enabled": "1",
                "https_enabled": "1",
                "https_port": "8443",
                "https_public_host": "70.12.247.84",
            },
        )

    def test_gpu_profile_selects_external_reverse_tunnel(self):
        completed = self._run("gpu")

        self.assertEqual(completed.returncode, 0, completed.stderr)
        values = self._values(completed.stdout)
        self.assertEqual(values["profile"], "gpu")
        self.assertEqual(values["transport"], "stream")
        self.assertEqual(
            values["server_url"],
            "https://i15a403.p.ssafy.io:8989",
        )
        self.assertEqual(values["commit_sequence_mode"], "trimmed")

    def test_test_profile_selects_new_streaming_stt_server(self):
        completed = self._run("test")

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            self._values(completed.stdout),
            {
                "profile": "test",
                "transport": "stream",
                "server_url": (
                    "ws://70.12.246.33:8000/ws/voice-stream"
                ),
                "commit_sequence_mode": "last_frame",
                "location_post_url": (
                    "http://i15A403.p.ssafy.io:8080"
                    "/api/v1/driving/location"
                ),
                "location_forward_interval_sec": "1",
                "location_phone_interval_sec": "1",
                "location_sim_route": "approach",
                "location_window_sec": "15",
                "rest_recommendations_url": (
                    "http://i15A403.p.ssafy.io:8080"
                    "/api/v1/driving/recommendations"
                ),
                "rest_recommendation_interval_sec": "5",
                "pcm_reply_enabled": "1",
                "https_enabled": "1",
                "https_port": "8443",
                "https_public_host": "70.12.247.84",
            },
        )

    def test_test_rest_profile_keeps_wav_fallback(self):
        completed = self._run("test-rest")

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            self._values(completed.stdout),
            {
                "profile": "test-rest",
                "transport": "rest",
                "server_url": "http://70.12.246.33:8000/voice",
                "commit_sequence_mode": "none",
                "location_post_url": (
                    "http://i15A403.p.ssafy.io:8080"
                    "/api/v1/driving/location"
                ),
                "location_forward_interval_sec": "1",
                "location_phone_interval_sec": "1",
                "location_sim_route": "approach",
                "location_window_sec": "15",
                "rest_recommendations_url": (
                    "http://i15A403.p.ssafy.io:8080"
                    "/api/v1/driving/recommendations"
                ),
                "rest_recommendation_interval_sec": "5",
                "pcm_reply_enabled": "1",
                "https_enabled": "1",
                "https_port": "8443",
                "https_public_host": "70.12.247.84",
            },
        )

    def test_custom_websocket_url_infers_stream_transport(self):
        completed = self._run(
            "custom",
            "--voice-url",
            "ws://192.168.0.10:9000/ws/voice-stream",
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        values = self._values(completed.stdout)
        self.assertEqual(values["profile"], "custom")
        self.assertEqual(values["transport"], "stream")
        self.assertEqual(values["commit_sequence_mode"], "last_frame")
        self.assertEqual(
            values["server_url"],
            "ws://192.168.0.10:9000/ws/voice-stream",
        )

    def test_custom_profile_requires_url(self):
        completed = self._run("custom")

        self.assertEqual(completed.returncode, 2)
        self.assertIn("--voice-url", completed.stderr)

    def test_location_post_api_is_an_independent_option(self):
        completed = self._run(
            "existing",
            "--location-url",
            "http://i15A403.p.ssafy.io:8080/api/v1/driving/location",
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        values = self._values(completed.stdout)
        self.assertEqual(
            values["location_post_url"],
            "http://i15A403.p.ssafy.io:8080/api/v1/driving/location",
        )
        self.assertEqual(values["location_forward_interval_sec"], "1")
        self.assertEqual(values["location_window_sec"], "15")

    def test_recommendations_api_is_an_independent_option(self):
        completed = self._run(
            "existing",
            "--recommendations-url",
            "http://server/api/v1/driving/recommendations",
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        values = self._values(completed.stdout)
        self.assertEqual(
            values["rest_recommendations_url"],
            "http://server/api/v1/driving/recommendations",
        )
        self.assertEqual(values["rest_recommendation_interval_sec"], "5")

    def test_https_can_be_disabled_or_moved_to_another_unprivileged_port(self):
        disabled = self._run("existing", "--no-https")
        moved = self._run("existing", "--https-port", "9443")

        self.assertEqual(disabled.returncode, 0, disabled.stderr)
        self.assertEqual(self._values(disabled.stdout)["https_enabled"], "0")
        self.assertEqual(moved.returncode, 0, moved.stderr)
        self.assertEqual(self._values(moved.stdout)["https_port"], "9443")


if __name__ == "__main__":
    unittest.main()
