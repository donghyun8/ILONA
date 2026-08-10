from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.orin import demo_cues
from src.orin.pico_audio import (
    LED_MODE_NORMAL,
    LED_MODE_WARNING,
    led_mode_for_kind,
)

REPO = Path(__file__).resolve().parents[1]


class DemoCueTableTest(unittest.TestCase):
    """큐 테이블이 시나리오와 LED 규칙에 맞는지."""

    def test_nine_cues_in_scenario_order(self):
        self.assertEqual(len(demo_cues.CUES), 9)
        self.assertEqual(
            [cue.key for cue in demo_cues.CUES],
            [str(n) for n in range(1, 10)],
        )

    def test_intervention_cues_blink_and_chat_cues_glow(self):
        for cue in demo_cues.CUES:
            led = led_mode_for_kind(cue.label)
            if cue.name in ("s2_wake1", "s3_wake2", "s3_wake3", "s3_reststop"):
                self.assertEqual(led, LED_MODE_WARNING, cue.name)
            else:
                self.assertEqual(led, LED_MODE_NORMAL, cue.name)

    def test_only_intervention_cues_have_wav_fallback(self):
        """대화 큐를 경고 WAV 로 대체하면 시연이 이상해진다 - 폴백 금지."""
        for cue in demo_cues.CUES:
            if cue.label == "voice_reply":
                self.assertIsNone(cue.fallback_level, cue.name)
            else:
                self.assertIsNotNone(cue.fallback_level, cue.name)


class DemoCueResolveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.asset_dir = Path(self.tmp.name) / "assets"
        self.asset_dir.mkdir()
        self.fallback_dir = Path(self.tmp.name) / "warnings"
        self.fallback_dir.mkdir()
        self.fallbacks = {}
        for level in (1, 2, 3):
            path = self.fallback_dir / f"level{level}.wav"
            path.write_bytes(b"RIFF-fake")
            self.fallbacks[level] = str(path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_prefers_the_rendered_line(self):
        cue = demo_cues.CUES_BY_NAME["s2_wake1"]
        rendered = self.asset_dir / "s2_wake1.wav"
        rendered.write_bytes(b"RIFF-line")

        path, used_fallback, reason = demo_cues.resolve_wav(
            cue, self.asset_dir, self.fallbacks
        )

        self.assertEqual(path, rendered)
        self.assertFalse(used_fallback)
        self.assertIsNone(reason)

    def test_intervention_cue_falls_back_to_level_wav(self):
        cue = demo_cues.CUES_BY_NAME["s3_wake3"]

        path, used_fallback, reason = demo_cues.resolve_wav(
            cue, self.asset_dir, self.fallbacks
        )

        self.assertEqual(str(path), self.fallbacks[3])
        self.assertTrue(used_fallback)

    def test_chat_cue_without_wav_reports_missing(self):
        cue = demo_cues.CUES_BY_NAME["s3_joke_a"]

        path, used_fallback, reason = demo_cues.resolve_wav(
            cue, self.asset_dir, self.fallbacks
        )

        self.assertIsNone(path)
        self.assertEqual(reason, "wav_missing")

    def test_inventory_reports_readiness_per_cue(self):
        rows = demo_cues.inventory(self.asset_dir, self.fallbacks)

        by_name = {row["name"]: row for row in rows}
        self.assertTrue(by_name["s2_wake1"]["ready"])   # 폴백으로 준비됨
        self.assertTrue(by_name["s2_wake1"]["fallback"])
        self.assertFalse(by_name["s1_greeting"]["ready"])


class DemoGateSourceTest(unittest.TestCase):
    """기본 서비스 무변경 원칙 - 게이트는 기본 False 이고 한 지점뿐이다."""

    SOURCE = (REPO / "src" / "orin" / "level_alert.py").read_text(
        encoding="utf-8"
    )

    def test_gate_defaults_off(self):
        self.assertIn("self.demo_suppress_interventions = False", self.SOURCE)

    def test_gate_sits_before_any_trigger_dispatch(self):
        match = re.search(
            r'if event_type == "warning_action_requested":(.*?)'
            r"if intervention_index >= 2",
            self.SOURCE,
            re.S,
        )
        self.assertIsNotNone(match)
        branch = match.group(1)
        gate_at = branch.index("if self.demo_suppress_interventions:")
        # 게이트가 억제 이벤트를 남기고 trigger 호출 전에 돌아나가야 한다.
        self.assertIn("warning_action_suppressed", branch)
        self.assertLess(gate_at, branch.index("trigger_kwargs"))

    def test_enabling_cancels_scheduled_retries(self):
        match = re.search(
            r"def set_demo_suppression\(.*?\n    def ", self.SOURCE, re.S
        )
        self.assertIsNotNone(match)
        self.assertIn("_cancel_retry()", match.group(0))

    def test_release_returns_and_clears_the_pending_action(self):
        self.assertIn("def demo_release_suppressed", self.SOURCE)


class DemoEndpointSourceTest(unittest.TestCase):
    SOURCE = (REPO / "orin_runtime.py").read_text(encoding="utf-8")

    def test_disable_releases_pending_through_complete_action(self):
        """시연 종료 후 사다리가 pending 에 갇히면 실서비스가 죽는다."""
        match = re.search(
            r"def set_demo_mode\(.*?\n@app", self.SOURCE, re.S
        )
        self.assertIsNotNone(match)
        body = match.group(0)
        self.assertIn("demo_release_suppressed()", body)
        self.assertIn('"demo_mode_exit"', body)
        self.assertIn("resume_wake()", body)

    def test_enable_mutes_microphone_without_killing_playback(self):
        match = re.search(
            r"def set_demo_mode\(.*?\n@app", self.SOURCE, re.S
        )
        self.assertIn(
            "pause_listening(keep_playback=True)", match.group(0)
        )

    def test_map_event_reuses_the_real_navigation_producer(self):
        match = re.search(
            r"def fire_demo_map\(.*?\n@app", self.SOURCE, re.S
        )
        self.assertIsNotNone(match)
        body = match.group(0)
        self.assertIn("_rest_area_snapshot()", body)
        self.assertIn('"rest_stop_guidance_started"', body)
        self.assertIn("guidance-demo-", body)


class DemoConsoleSourceTest(unittest.TestCase):
    # 콘솔은 홈 디렉터리에 산다. 다른 머신에서는 그 사용자의 홈을 본다.
    CONSOLE = Path.home() / "demo_console.sh"

    def test_console_exists_and_restores_normal_mode_on_exit(self):
        if not self.CONSOLE.is_file():
            self.skipTest("demo_console.sh 가 이 머신에 없음")
        source = self.CONSOLE.read_text(encoding="utf-8")

        # Ctrl-C 로 죽어도 평소 모드로 복귀해야 한다.
        self.assertIn("trap demo_off EXIT", source)
        self.assertIn('{"enabled": false}', source)
        # 큐 6 은 재생 완료 후 지도를 쏜다 (재생 중 지도는 문장을 자른다).
        self.assertIn("wait=true", source)
        self.assertIn("/api/orin/debug/demo/map", source)


if __name__ == "__main__":
    unittest.main()
