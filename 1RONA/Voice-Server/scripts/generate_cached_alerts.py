"""
알림 스크립트 문구들을 미리 TTS로 합성해 wav 캐싱.

문구 리스트는 아직 정식으로 제공되지 않아(2026-07-27 기준), 가이드 원안대로
예시 3~4개로 뼈대를 채워둔다 — 실제 문구가 정해지면 ALERT_PHRASES만 교체하고
다시 실행하면 된다.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import CACHED_ALERTS_DIR, DEFAULT_VOICE_PROFILE_ID  # noqa: E402
from server.tts_service import synthesize_stream  # noqa: E402
from server.utils.logger import get_logger  # noqa: E402

logger = get_logger(__name__)

MANIFEST_PATH = CACHED_ALERTS_DIR / "manifest.json"

# TODO: 실제 경고 문구 목록이 정해지면 교체 (예시)
ALERT_PHRASES = [
    {"alert_id": "default_alert", "text": "졸음이 감지됐어요, 안전한 곳에 정차하세요"},
    {"alert_id": "mild_warning", "text": "졸음이 좀 느껴지는 것 같아, 창문 열고 환기 한번 해볼까?"},
    {"alert_id": "rest_area_suggestion", "text": "졸음 감지됐어, 3km 앞 휴게소로 안내할게"},
    {"alert_id": "urgent_warning", "text": "많이 졸려 보여, 지금 바로 안전한 곳에 정차해서 좀 쉬어야 해"},
]


def generate_all(profile_id: str = DEFAULT_VOICE_PROFILE_ID) -> None:
    """ALERT_PHRASES를 profile_id 프로필로 일괄 합성해 cached_alerts/{alert_id}.wav로 저장하고
    cached_alerts/manifest.json에 문구-파일 매핑을 기록한다."""
    CACHED_ALERTS_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {}

    for entry in ALERT_PHRASES:
        alert_id, text = entry["alert_id"], entry["text"]
        out_path = CACHED_ALERTS_DIR / f"{alert_id}.wav"

        start = time.perf_counter()
        chunks = list(synthesize_stream(text, profile_id))
        audio = np.frombuffer(b"".join(chunks), dtype=np.int16)
        sf.write(str(out_path), audio, 32000)
        elapsed = time.perf_counter() - start

        duration_sec = len(audio) / 32000
        logger.info(f"알림 합성 완료: {alert_id} ({elapsed:.1f}s, 오디오 {duration_sec:.2f}s) -> {out_path}")

        manifest[alert_id] = {
            "text": text,
            "file": out_path.name,
            "duration_sec": round(duration_sec, 2),
            "profile_id": profile_id,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }

    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(f"manifest.json 저장 완료: {MANIFEST_PATH} ({len(manifest)}개 알림)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile-id", default=DEFAULT_VOICE_PROFILE_ID, help="합성에 사용할 화자 프로필 ID")
    args = parser.parse_args()
    generate_all(args.profile_id)
