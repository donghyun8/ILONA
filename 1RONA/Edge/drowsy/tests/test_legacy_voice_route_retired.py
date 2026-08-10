import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class LegacyVoiceRouteTest(unittest.TestCase):
    """폐기 라우트 `/ws/voice` 를 우리 쪽에서 다이얼하지 않아야 한다.

    서버에 구 라우트가 아직 살아 있어 101로 붙는다(EC2 access_log 2026-08-07
    01:27:19). 101만 보고는 현행 프로토콜인지 알 수 없으므로, 잘못된 설정이
    조용히 통과한다. 그래서 클라이언트 쪽에서 그 주소가 나올 길을 막는다.
    """

    def test_config_default_does_not_dial_the_legacy_route(self):
        # _expand_env 는 셸과 달리 "환경변수가 없을 때만" 기본값을 쓴다.
        # 예전 기본값(ws://127.0.0.1:8000/ws/voice)은 start 스크립트를 거치지
        # 않고 orin_runtime.py 를 직접 띄우면 그대로 발동했다.
        import os

        import yaml

        from src.orin.supervisor import _expand_env

        saved = os.environ.pop("ILONA_VOICE_WS_URL", None)
        try:
            config = _expand_env(
                yaml.safe_load((REPO / "config" / "orin_mvp.yaml").read_text())
            )
        finally:
            if saved is not None:
                os.environ["ILONA_VOICE_WS_URL"] = saved

        self.assertEqual(config["voice"]["server_url"], "")

    def test_no_source_or_config_points_at_the_legacy_route(self):
        import re

        offenders = []
        for path in list((REPO / "src").rglob("*.py")) + [
            REPO / "orin_runtime.py",
            REPO / "config" / "orin_mvp.yaml",
            REPO / "start_drowsy_phone_test.sh",
        ]:
            if not path.is_file():
                continue
            for number, line in enumerate(
                path.read_text(errors="replace").splitlines(), start=1
            ):
                if re.search(r"/ws/voice(?![-\w])", line):
                    # 설명하는 주석은 허용한다. 실제 값으로 쓰는 것만 잡는다.
                    stripped = line.strip()
                    if stripped.startswith("#") or stripped.startswith("//"):
                        continue
                    offenders.append(f"{path.relative_to(REPO)}:{number}")

        self.assertEqual(offenders, [], f"레거시 라우트 참조: {offenders}")

    def test_normalization_still_refuses_to_rewrite_the_legacy_path(self):
        # 이건 고칠 수 없다 - 사용자가 명시한 경로를 말없이 바꾸면 더 나쁘다.
        # 대신 그 경로가 우리 설정에서 나오지 않게 막는 것이 위 두 테스트다.
        from src.orin.edge_voice_service import normalize_voice_ws_url

        self.assertEqual(
            normalize_voice_ws_url("wss://host:8989"),
            "wss://host:8989/ws/voice-stream",
        )
        self.assertEqual(
            normalize_voice_ws_url("wss://host:8989/ws/voice"),
            "wss://host:8989/ws/voice",
        )


if __name__ == "__main__":
    unittest.main()
