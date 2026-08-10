from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.orin.pico_audio import (
    LED_MODE_NORMAL,
    LED_MODE_WARNING,
    led_mode_for_kind,
    parse_play_start_payload,
    play_start_payload,
)


class LedModeClassificationTest(unittest.TestCase):
    """사용자 규칙(2026-08-08): 경고 트리거와 4초 단위 개입은 모두 경고(점멸),
    고정 점등은 일상 대화뿐이다."""

    def test_conversation_reply_is_solid(self):
        self.assertEqual(led_mode_for_kind("voice_reply"), LED_MODE_NORMAL)

    def test_dynamic_intervention_blinks(self):
        # 2~4차 개입(서버 생성 문장)이 허브에 실려 올 때의 kind.
        self.assertEqual(
            led_mode_for_kind("intervention_dynamic"), LED_MODE_WARNING
        )

    def test_level_warning_wav_blinks(self):
        # 1차 캐시 WAV 는 label 로 판정된다.
        for label in ("level1_warning", "level2_warning", "level3_warning"):
            self.assertEqual(led_mode_for_kind(label), LED_MODE_WARNING)

    def test_unknown_kind_defaults_to_warning(self):
        """모르는 종류는 점멸이다.

        경고가 차분한 고정 점등으로 나가는 것(위험 신호 소실)보다 대화가
        깜빡이는 것(시각적 과잉)이 덜 위험하다.
        """
        self.assertEqual(led_mode_for_kind("something_new"), LED_MODE_WARNING)
        self.assertEqual(led_mode_for_kind(""), LED_MODE_WARNING)
        self.assertEqual(led_mode_for_kind(None), LED_MODE_WARNING)


class LedModeWirePayloadTest(unittest.TestCase):
    def test_payload_carries_the_led_byte(self):
        payload = play_start_payload(16000, 1, 16, 0, LED_MODE_WARNING)

        self.assertEqual(len(payload), 13)
        self.assertEqual(payload[-1], LED_MODE_WARNING)
        self.assertEqual(
            parse_play_start_payload(payload)["led_mode"], LED_MODE_WARNING
        )

    def test_default_is_normal_conversation(self):
        payload = play_start_payload(16000, 1, 16, 104320)

        self.assertEqual(payload[-1], LED_MODE_NORMAL)


class LedModeRoutingTest(unittest.TestCase):
    """재생 경로가 kind/label 을 실제로 LED 판정에 넘기는지 - 소스 불변식."""

    ROOT = Path(__file__).resolve().parents[1]

    def test_stream_path_routes_by_hub_kind(self):
        source = (self.ROOT / "src" / "orin" / "pico_stream.py").read_text(
            encoding="utf-8"
        )

        self.assertIn(
            'led_mode=led_mode_for_kind(str(metadata.get("kind") or ""))',
            source,
        )

    def test_wav_path_routes_by_label(self):
        source = (self.ROOT / "src" / "orin" / "pico_stream.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("led_mode=led_mode_for_kind(label)", source)

    def test_pico_test_endpoint_blinks(self):
        """레벨 경고 WAV 시험 엔드포인트는 점멸이어야 육안 검증이 된다."""
        source = (self.ROOT / "orin_runtime.py").read_text(encoding="utf-8")

        self.assertIn("led_mode=LED_MODE_WARNING", source)


if __name__ == "__main__":
    unittest.main()
