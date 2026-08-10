from __future__ import annotations

import re
import unittest
from pathlib import Path

from _paths import EDGE_VOICE_ROOT


class SendTimeoutIsolationTest(unittest.TestCase):
    """수신 데드라인이 송신 타임아웃으로 새면 안 된다.

    WSClient 는 소켓 하나를 송신·수신 스레드가 공유한다. 예전 `_recv_exact` 는
    `self.sock.settimeout(remain)` 으로 수신 데드라인을 걸었는데, 그 값이 곧
    `sendall` 의 상한이 됐다. 수신 루프의 데드라인이 1초(잔여는 그보다 짧다)라
    PCM 을 초당 50프레임 밀어넣던 송신이 순간 정체 한 번에 타임아웃났다.

    실측 2026-08-09 19:57:16 — 발화 시작 1.4초 뒤
        voice_stream_connection_failed  error="The write operation timed out"
    CLOSE 프레임은 오지 않았다. 서버는 그때까지 PCM 을 24초간 정상 수신 중이었고
    (서버팀 확인), 터널도 안 끊겼다. 즉 우리가 멀쩡한 세션을 스스로 버렸다.
    """

    def source(self) -> str:
        path = EDGE_VOICE_ROOT / "capture_ws.py"
        if not path.is_file():
            self.skipTest(
                f"edge2server 를 찾지 못했다 ({EDGE_VOICE_ROOT}). "
                "ILONA_EDGE_VOICE_ROOT 로 경로를 지정하면 이 테스트가 돈다."
            )
        return path.read_text(encoding="utf-8")

    def test_receive_never_mutates_the_shared_socket_timeout(self):
        source = self.source()
        match = re.search(
            r"def _recv_exact\(.*?\n    def ", source, re.S
        )
        self.assertIsNotNone(match, "_recv_exact 를 찾지 못했다")

        self.assertNotIn(
            "settimeout",
            match.group(0),
            "수신이 소켓 타임아웃을 바꾸면 그 값이 sendall 에도 적용된다",
        )
        # 데드라인은 select 로 지킨다.
        self.assertIn("_wait_readable", match.group(0))

    def test_socket_timeout_is_pinned_to_the_send_budget(self):
        source = self.source()

        self.assertIn("WS_SEND_TIMEOUT_S", source)
        self.assertIn("self.sock.settimeout(WS_SEND_TIMEOUT_S)", source)
        # 송신 여유는 수신 데드라인(1초)보다 훨씬 커야 한다.
        match = re.search(
            r'WS_SEND_TIMEOUT_S = float\(os\.environ\.get\(\s*"WS_SEND_TIMEOUT_S",\s*"([0-9.]+)"',
            source,
        )
        self.assertIsNotNone(match)
        self.assertGreaterEqual(float(match.group(1)), 10.0)

    def test_tls_buffered_data_is_not_missed_by_select(self):
        """select 는 TLS 내부 버퍼를 못 본다. 먼저 확인하지 않으면 멈춘다."""
        source = self.source()
        match = re.search(r"def _wait_readable\(.*?\n    def ", source, re.S)
        self.assertIsNotNone(match)
        body = match.group(0)

        self.assertIn("pending", body)
        pending_at = body.index("pending")
        select_at = body.index("select.select")
        self.assertLess(
            pending_at,
            select_at,
            "TLS pending 확인이 select 보다 먼저여야 한다",
        )

    def test_close_code_is_recorded_for_the_server_team(self):
        """1006/1000/1011 이 원인 방향을 가른다 - 버리면 안 된다."""
        path = EDGE_VOICE_ROOT / "voice_stream_client.py"
        if not path.is_file():
            self.skipTest("edge2server 를 찾지 못했다")
        source = path.read_text(encoding="utf-8")

        self.assertIn("voice_stream_closed_by_peer", source)
        self.assertIn("close_code", source)


class FrameResyncTest(unittest.TestCase):
    """프레임을 읽기 시작했으면 끝까지 읽어야 한다.

    중간에 데드라인으로 포기하면 읽다 만 바이트가 버퍼에 남고, 다음 호출이
    그 중간을 새 프레임 헤더로 해석한다 - 스트림 동기가 영구히 깨진다.

    실측 2026-08-09 20:44: 응답 오디오가 total_chunks=1 로 한 덩어리
    (100~300KB)라 터널에서 1초를 넘겼는데, 수신 루프 데드라인이 1초였다.
    매 오디오 프레임이 잘렸고 파싱이 어긋나 텍스트 바이트를 CLOSE 코드로
    읽었다(close_code=9592 = b"%x"). 증상은 "reply_start 는 오는데 오디오가
    영영 안 옴 → 서버 처리 중에서 멈춤".
    """

    def source(self) -> str:
        path = EDGE_VOICE_ROOT / "capture_ws.py"
        if not path.is_file():
            self.skipTest("edge2server 를 찾지 못했다")
        return path.read_text(encoding="utf-8")

    def test_frame_body_gets_its_own_budget(self):
        source = self.source()
        match = re.search(r"def _recv_frame\(.*?\n    def ", source, re.S)
        self.assertIsNotNone(match)
        body = match.group(0)

        self.assertIn("body_deadline", body)
        self.assertIn("WS_FRAME_TIMEOUT_S", body)
        # 헤더 2바이트만 호출자 데드라인을 쓰고, 나머지는 연장된 예산을 쓴다.
        self.assertIn("self._recv_exact(2, deadline)", body)
        self.assertNotIn("self._recv_exact(n, deadline)", body)

    def test_frame_budget_is_generous_enough_for_one_audio_blob(self):
        """응답 오디오가 한 덩어리로 300KB 를 넘을 수 있다."""
        source = self.source()
        match = re.search(
            r'WS_FRAME_TIMEOUT_S = float\(os\.environ\.get\(\s*"WS_FRAME_TIMEOUT_S",\s*"([0-9.]+)"',
            source,
        )
        self.assertIsNotNone(match)
        self.assertGreaterEqual(float(match.group(1)), 20.0)

    def test_bogus_close_code_is_reported_not_swallowed(self):
        """동기가 깨진 것을 정상 종료로 처리하면 원인을 못 찾는다."""
        source = self.source()

        self.assertIn("프레임 동기 깨짐", source)
        self.assertIn("1000 <= code <= 1015", source)


if __name__ == "__main__":
    unittest.main()