from __future__ import annotations

import re
import unittest
from pathlib import Path

from _paths import EDGE_VOICE_ROOT

REPO = Path(__file__).resolve().parents[1]


class PauseKeepsDollReplyTest(unittest.TestCase):
    """마이크 pause 가 재생 중인 인형 응답을 죽이지 않게 한다.

    pause 는 두 곳에서 온다:

      경고 선점 (level_alert)          -> 재생 중 응답을 취소해야 한다
      인형 재생 에코 방지 (runtime)     -> 그 응답을 살려야 한다

    구분이 없으면: 응답 재생 시작 -> 에코 방지 pause 전송 -> capture 가
    cancel_active(include_committed=True) 실행 -> 방금 시작한 그 응답이 끊긴다.

    wav_complete 에서는 응답이 이미 통째로 런타임에 넘어와 있어 취소가 재생에
    닿지 않았지만, pcm_stream 은 아직 capture 를 지나는 중이라 실제로 끊겼다.
    실측 2026-08-08 13:45~46 (pcm_stream 전환 직후): 4턴 연속으로 시작 98ms 만에
    reason=warning_preempted_voice, received_chunks=0 으로 취소 — 인형은 무음,
    UI 는 "서버처리중" 에서 멈춤. 구분자가 keep_playback 플래그다.
    """

    def _capture_source(self) -> str:
        path = EDGE_VOICE_ROOT / "capture_stream.py"
        if not path.is_file():
            self.skipTest(
                f"edge2server 를 찾지 못했다 ({EDGE_VOICE_ROOT}). "
                "ILONA_EDGE_VOICE_ROOT 로 경로를 지정하면 이 테스트가 돈다."
            )
        return path.read_text(encoding="utf-8")

    def test_capture_pause_cancels_only_without_keep_playback(self):
        source = self._capture_source()
        # pause 분기만 떼어낸다: 다음 분기(elif) 전까지.
        match = re.search(
            r'if control == "pause":(.*?)elif control ==',
            source,
            re.S,
        )
        self.assertIsNotNone(match, "pause 분기를 찾지 못했다")
        pause_branch = match.group(1)

        self.assertIn("cancel_active", pause_branch)
        cancel_at = pause_branch.index("cancel_active")
        gate_at = pause_branch.index("if not _pending_pause_keep_playback")
        self.assertLess(
            gate_at,
            cancel_at,
            "cancel_active 가 keep_playback 게이트 없이 실행된다 — "
            "에코 방지 pause 가 재생 중인 응답을 다시 끊게 된다",
        )
        # 마이크 정지 자체는 keep_playback 여부와 무관하게 항상 일어나야 한다.
        self.assertIn('state = "PAUSED"', pause_branch)

    def test_capture_reads_keep_playback_from_the_control_command(self):
        source = self._capture_source()

        self.assertIn(
            'command_action == "pause" and bool(command.get("keep_playback"))',
            source,
        )
        # 컨트롤 파일이 없는 단독 실행은 메타데이터가 없으므로 보수적으로
        # 구 동작(취소)이어야 한다.
        fallback = re.search(
            r"if not CONTROL_FILE or not CONTROL_TOKEN:(.*?)return signal_action",
            source,
            re.S,
        )
        self.assertIsNotNone(fallback)
        self.assertIn(
            "_pending_pause_keep_playback = False", fallback.group(1)
        )

    def test_runtime_echo_guard_pauses_with_keep_playback(self):
        source = (REPO / "orin_runtime.py").read_text(encoding="utf-8")
        match = re.search(
            r"def _report_pico_playback\(.*?\n(?=def |@app)", source, re.S
        )
        self.assertIsNotNone(match, "_report_pico_playback 을 찾지 못했다")

        self.assertIn(
            "pause_listening(keep_playback=True)",
            match.group(0),
            "인형 재생 시작의 에코 방지 pause 는 응답을 살려야 한다",
        )

    def test_warning_path_keeps_the_cancelling_pause(self):
        """경고는 재생 중 응답을 계속 선점해야 한다 — 기본값(False) 유지."""
        source = (REPO / "src" / "orin" / "level_alert.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("self.edge_voice.pause_listening()", source)
        self.assertNotIn(
            "self.edge_voice.pause_listening(keep_playback=True)", source
        )

    def test_service_forwards_the_flag_into_the_control_command(self):
        source = (REPO / "src" / "orin" / "edge_voice_service.py").read_text(
            encoding="utf-8"
        )

        self.assertIn(
            "def pause_listening(self, *, keep_playback: bool = False)",
            source,
        )
        self.assertIn('command["keep_playback"] = True', source)


if __name__ == "__main__":
    unittest.main()
