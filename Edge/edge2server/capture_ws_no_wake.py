#!/usr/bin/env python3
"""시동어를 건너뛰는 S2S WebSocket 반복 테스트 진입점.

운영용 ``capture.py``와 ``capture_ws.py``는 수정하지 않는다. 이 파일은 테스트할
때만 ``capture.build_oww``를 즉시 감지되는 가짜 시동어로 바꾼다.

동작:

    실행
    → 약 80ms 안에 자동으로 LISTEN 진입
    → VAD 발화 시작/종료
    → /ws/voice 전송
    → STT/LLM/TTS 이벤트와 응답 오디오 처리
    → 응답 종료 뒤 자동으로 다음 LISTEN 진입

따라서 실제 시동어를 말할 필요가 없다. Ctrl+C를 누를 때까지 반복한다.
이 파일은 테스트 전용이며 서비스 실행에는 기존 ``capture_ws.py``를 사용한다.
"""

from __future__ import annotations

import os
import sys
import time
import inspect
from pathlib import Path

import capture

# 첨부된 capture_ws.py는 턴 저장 API가 있는 capture.py를 기준으로 작성됐다.
# 현재 Orin 통합본처럼 해당 API가 없는 capture.py에서도 import가 실패하지 않게
# 테스트 전용 no-op 호환 필드를 먼저 제공한다.
_CAPTURE_HAS_TURN_API = hasattr(capture, "save_turn")
if not _CAPTURE_HAS_TURN_API:
    capture.SAVE_TURNS = False
    capture.TURN_DIR = Path("turns")

    def _noop_save_turn(_turn_id, _sent_wav, _reply_wav, _meta):
        return None

    capture.save_turn = _noop_save_turn

try:
    import capture_ws
except ImportError as exc:
    raise SystemExit(
        "capture_ws.py가 같은 디렉터리에 필요합니다. "
        "/home/orin/edge2server/capture_ws.py 경로를 확인하세요."
    ) from exc


class ImmediateTestWakeWord:
    """WAKE 상태에서 첫 오디오 청크를 받으면 즉시 감지 결과를 반환한다."""

    def predict(self, _audio):
        return {"test_auto_listen": 1.0}

    def reset(self):
        return None


def build_immediate_test_wakeword():
    print(
        "[TEST] 시동어 검사를 건너뜁니다. "
        "실행 직후와 매 턴 종료 후 자동으로 발화를 기다립니다."
    )
    return ImmediateTestWakeWord(), 0.5, "TEST_AUTO_LISTEN"


def install_test_transport() -> None:
    ws_url = capture_ws.WS_URL
    if not ws_url:
        raise SystemExit(
            "WS_URL이 없습니다. 예: "
            "export WS_URL=ws://70.12.246.24:8000/ws/voice"
        )

    # capture_ws.py 운영판과 동일한 WebSocket 송수신 경로를 사용한다.
    # 새 capture.py는 세 번째 positional turn_id를 넘기고, 기존 Orin 통합본은
    # trace_id 등 계측 인자를 keyword로 넘긴다. 양쪽을 같은 turn_id로 맞춘다.
    original_send = capture.send_utterance
    original_parameters = inspect.signature(original_send).parameters
    if "trace_id" in original_parameters:

        def send_utterance_compat(wav_bytes, dur, *args, **kwargs):
            turn_id = (
                kwargs.get("turn_id")
                or kwargs.get("trace_id")
                or (args[0] if args else None)
                or f"test-{time.monotonic_ns()}"
            )
            return capture_ws.send_utterance_ws(wav_bytes, dur, str(turn_id))

        capture.send_utterance = send_utterance_compat
    else:
        capture.send_utterance = capture_ws.send_utterance_ws

    if _CAPTURE_HAS_TURN_API and hasattr(capture_ws, "save_turn_with_stages"):
        capture.save_turn = capture_ws.save_turn_with_stages

    # capture.py의 '응답 없음' 및 턴 저장 분기가 전송이 설정됐다고 인식하게 한다.
    capture.SERVER_URL = ws_url

    # openWakeWord 모델 생성·다운로드·추론만 테스트용 즉시 감지기로 교체한다.
    capture.build_oww = build_immediate_test_wakeword


def main() -> None:
    install_test_transport()
    print(
        f"[TEST] WebSocket={capture_ws.WS_URL} | "
        f"LISTEN timeout={capture.LISTEN_TIMEOUT_MS / 1000:.1f}s"
    )
    print("[TEST] 마이크에 바로 말하세요. 종료: Ctrl+C")
    capture.main()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n테스트를 종료합니다.")
        sys.exit(0)
