import unittest
from pathlib import Path

from _paths import EDGE_VOICE_ROOT

REPO = Path(__file__).resolve().parents[1]
EDGE = EDGE_VOICE_ROOT


class IdleKeepaliveTest(unittest.TestCase):
    """유휴 WebSocket 이 조용히 죽는 것을 막는다.

    TCP 는 상대가 사라져도 이쪽에서 쓸 때까지 모른다. 실측 2026-08-07 (EC2 경유 +
    폰 LTE): 15분에 재연결 10회, 그중 7건이 `server_disconnected_during_utterance`.
    이름과 달리 발화 중에 끊긴 것이 아니라, 유휴 중 이미 죽어 있던 연결을 발화
    시점에 발견한 것이다. 그 턴은 통째로 버려지고 폴백까지 간다.
    """

    def setUp(self):
        if not EDGE.is_dir():
            self.skipTest("edge2server 가 이 머신에 없음")

    def test_wsclient_can_send_a_ping(self):
        source = (EDGE / "capture_ws.py").read_text()

        self.assertIn("def send_ping(self", source)
        self.assertIn("self._send_frame(PING", source)

    def test_tcp_keepalive_is_enabled_on_connect(self):
        source = (EDGE / "capture_ws.py").read_text()

        self.assertIn("def _enable_tcp_keepalive(", source)
        self.assertIn("SO_KEEPALIVE", source)
        # 플랫폼에 없는 옵션은 건너뛰어야 한다. 하드 참조하면 임포트가 깨진다.
        self.assertIn("getattr(socket, name, None)", source)
        self.assertIn("_enable_tcp_keepalive(raw_socket)", source)

    def test_ping_is_sent_only_while_idle(self):
        # 발화 중에 프레임을 끼워 넣으면 오디오 스트림 타이밍을 흔든다.
        source = (EDGE / "voice_stream_client.py").read_text()
        idle = source.split("except queue.Empty:")[1].split("if kind ==")[0]

        self.assertIn("ws.send_ping()", idle)
        self.assertIn("self.keepalive_sec", idle)

    def test_send_resets_the_idle_timer(self):
        # 보낸 직후에도 ping 을 쏘면 무의미한 프레임이 쌓인다.
        source = (EDGE / "voice_stream_client.py").read_text()

        self.assertGreaterEqual(source.count("last_sent_at = time.monotonic()"), 3)

    def test_keepalive_is_configurable_and_disablable(self):
        source = (EDGE / "voice_stream_client.py").read_text()

        self.assertIn("ILONA_VOICE_WS_KEEPALIVE_SEC", source)
        # 0 이면 꺼져야 한다. 진단할 때 되돌릴 수단이 필요하다.
        self.assertIn("self.keepalive_sec > 0", source)

    def test_os_is_imported(self):
        # os.environ 을 쓰면서 import 를 빼면 첫 연결에서 죽는다.
        source = (EDGE / "voice_stream_client.py").read_text()
        self.assertIn("\nimport os\n", source)


class DynamicFallbackTimeoutTest(unittest.TestCase):
    """서버가 늦으면 캐시 WAV 로 넘어가는 시간."""

    def test_default_is_still_eight_seconds(self):
        # 코드 기본값은 보수적으로 두고, 배포 설정에서 줄인다.
        source = (REPO / "src" / "orin" / "level_alert.py").read_text()

        self.assertIn('"ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC", "8"', source)

    def test_deployment_shortens_it(self):
        # 실측 2026-08-07 개입 #3: llm_result 는 212ms 에 나왔는데 재생은 8.27초.
        # 연결이 죽어 있으면 폴백 시간을 통째로 기다린다. 캐시 WAV 는 이미
        # 준비돼 있으므로 기다릴 이유가 없다.
        script = (REPO / "scripts" / "restart_runtime_with_pico.sh").read_text()

        self.assertIn("ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC=4", script)

    def test_shortened_value_still_clears_a_healthy_reply(self):
        # 정상 응답 실측 1,115ms(개입 #2). 4초는 3.5배 여유다.
        script = (REPO / "scripts" / "restart_runtime_with_pico.sh").read_text()
        import re

        m = re.search(r"ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC=([0-9.]+)", script)
        self.assertIsNotNone(m)
        self.assertGreaterEqual(float(m.group(1)), 3.0)

    def test_keepalive_is_set_in_deployment(self):
        script = (REPO / "scripts" / "restart_runtime_with_pico.sh").read_text()

        self.assertIn("ILONA_VOICE_WS_KEEPALIVE_SEC=15", script)


if __name__ == "__main__":
    unittest.main()
