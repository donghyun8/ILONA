from __future__ import annotations

import time
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.orin.conversation import ConversationCoordinator


class FakeEdgeVoice:
    def __init__(self):
        self.listen_calls = []
        self.wake_calls = 0

    def status(self):
        return {
            "running": True,
            "transport": "websocket_stream",
            "server_connected": True,
        }

    def request_listen(self, *, drowsiness_context=None):
        self.listen_calls.append(drowsiness_context)
        return True

    def resume_wake(self, **kwargs):
        self.wake_calls += 1
        return True


def wait_for(predicate, timeout_sec=2.0):
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class ConversationReplyTimeoutTest(unittest.TestCase):
    """서버 응답이 안 올 때 UI 가 "서버 처리 중"에서 영원히 멈추는 것을 막는다.

    엣지 클라이언트에는 응답 대기 타임아웃이 없다(2026-08-08 서버팀 질의로
    확인). 발화가 커밋됐는데 서버가 응답을 못 만들면 아무 이벤트도 오지 않아
    화면이 굳은 것처럼 보였다. 커밋(voice_utterance_captured)에서 감시를 걸고,
    reply_start 계열이 오면 풀고, 넘기면 conversation_reply_timeout 을 알린 뒤
    재청취한다.
    """

    def make(self, tmp_suffix: str, timeout_sec: float):
        edge = FakeEdgeVoice()
        events = []
        coordinator = ConversationCoordinator(
            edge_voice=edge,
            event_sink=lambda payload: events.append(dict(payload)) or payload,
            log_path=Path("/tmp") / f"conv_test_{tmp_suffix}.jsonl",
        )
        coordinator.reply_timeout_sec = timeout_sec
        result = coordinator.start()
        self.assertTrue(result.get("ok"), result)
        return coordinator, edge, events

    def types(self, events):
        return [event.get("type") for event in events]

    def test_timeout_emits_notice_and_reopens_listen(self):
        coordinator, edge, events = self.make("fire", timeout_sec=0.05)
        try:
            coordinator.annotate_edge_event(
                {"type": "voice_utterance_captured"}
            )

            self.assertTrue(
                wait_for(
                    lambda: "conversation_reply_timeout" in self.types(events)
                ),
                self.types(events),
            )
            # 타임아웃 뒤 0.15초 재시도 타이머가 청취를 다시 연다.
            self.assertTrue(
                wait_for(
                    lambda: any(
                        event.get("type") == "conversation_listen_started"
                        and event.get("source") == "reply_timeout_retry"
                        for event in events
                    )
                ),
                self.types(events),
            )
            timeout_event = next(
                event
                for event in events
                if event.get("type") == "conversation_reply_timeout"
            )
            self.assertEqual(timeout_event.get("waited_sec"), 0.05)
        finally:
            coordinator.stop()

    def test_reply_start_moves_to_stage2_not_disarm(self):
        """reply_start 로 감시를 풀면 안 된다.

        서버가 시작만 알리고 오디오를 못 보낸 채 죽는 경우가 실제로 있다
        (실측 2026-08-09 19:51). 그때 화면이 "서버 처리 중"에서 영원히 멈춘다.
        """
        coordinator, edge, events = self.make("stage2", timeout_sec=0.05)
        coordinator.reply_audio_timeout_sec = 0.05
        try:
            coordinator.annotate_edge_event(
                {"type": "voice_utterance_captured"}
            )
            coordinator.annotate_edge_event({"type": "reply_start"})

            self.assertTrue(
                wait_for(
                    lambda: any(
                        e.get("type") == "conversation_reply_timeout"
                        and e.get("stage") == 2
                        for e in events
                    )
                ),
                self.types(events),
            )
        finally:
            coordinator.stop()

    def test_reply_end_disarms_the_watchdog(self):
        coordinator, edge, events = self.make("disarm", timeout_sec=0.08)
        coordinator.reply_audio_timeout_sec = 0.08
        try:
            coordinator.annotate_edge_event(
                {"type": "voice_utterance_captured"}
            )
            coordinator.annotate_edge_event({"type": "reply_start"})
            coordinator.annotate_edge_event({"type": "reply_end"})

            time.sleep(0.3)
            self.assertNotIn(
                "conversation_reply_timeout", self.types(events)
            )
        finally:
            coordinator.stop()

    def test_generation_cancel_disarms_without_false_alarm(self):
        coordinator, edge, events = self.make("cancel", timeout_sec=0.08)
        try:
            coordinator.annotate_edge_event(
                {"type": "voice_utterance_captured"}
            )
            coordinator.annotate_edge_event(
                {"type": "voice_generation_cancelled"}
            )

            time.sleep(0.25)
            self.assertNotIn(
                "conversation_reply_timeout", self.types(events)
            )
        finally:
            coordinator.stop()

    def test_stop_cancels_a_pending_watchdog(self):
        coordinator, edge, events = self.make("stop", timeout_sec=0.08)
        coordinator.annotate_edge_event({"type": "voice_utterance_captured"})
        coordinator.stop()

        time.sleep(0.25)
        self.assertNotIn("conversation_reply_timeout", self.types(events))

    def test_zero_disables_the_watchdog(self):
        coordinator, edge, events = self.make("off", timeout_sec=0)
        try:
            coordinator.annotate_edge_event(
                {"type": "voice_utterance_captured"}
            )
            self.assertFalse(
                coordinator.status().get("reply_watchdog_pending")
            )
        finally:
            coordinator.stop()

    def test_ui_shows_the_timeout(self):
        page = (
            Path(__file__).resolve().parents[1] / "conversation_ui.html"
        ).read_text(encoding="utf-8")

        self.assertIn("conversation_reply_timeout", page)
        self.assertIn("응답 시간 초과", page)
        # 재청취 라벨이 타임아웃 설명(detail)을 지우지 않아야 사용자가 읽는다.
        self.assertIn("reply_timeout_retry", page)


if __name__ == "__main__":
    unittest.main()
