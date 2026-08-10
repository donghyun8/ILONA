"""
졸음 단계별 고정 경고 TTS 시안 생성 (임시 검증용).

비전센서 졸음 단계(0 정상 / 1 초기 / 2 개선없음 / 3 위급)별 고정 문구를
현재 등록된 화자 프로필로 합성해 들어볼 수 있게 만든다.

주의: **어조는 여기서 정할 수 없다.** GPT-SoVITS에는 감정 파라미터가 없고, 출력
어조는 전적으로 참조 음성(ref_audio)의 프로소디를 따라간다. 지금은 프로필이 하나뿐이라
세 단계가 전부 같은 톤으로 나온다 — 단계별 어조를 만들려면 그 어조로 녹음된 참조 음성이
단계 수만큼 필요하다. 이 스크립트는 그 사실을 귀로 확인하고, 문구 자체의 길이·끊김·
발음을 점검하는 용도다.

컨테이너 안에서 실행한다 (GPT-SoVITS API가 컨테이너 내부 전용 포트라):
    docker exec ilona-voice-ai python scripts/generate_level_alerts_temp.py
"""

import argparse
import io
import json
import sys
import time
from pathlib import Path

import numpy as np
import requests
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import (  # noqa: E402
    CACHED_ALERTS_DIR,
    DEFAULT_VOICE_PROFILE_ID,
    TTS_API_HOST,
    TTS_API_PORT,
    TTS_MIN_CHUNK_LENGTH,
    TTS_OVERLAP_LENGTH,
    TTS_OUTPUT_SAMPLE_RATE,
)
from server.voice_profile import get_profile  # noqa: E402

BASE_URL = f"http://{TTS_API_HOST}:{TTS_API_PORT}"

# 비전센서 졸음 단계별 고정 문구.
# ref_profile은 "이 어조를 내려면 어떤 참조 음성이 필요한가"를 적어둔 자리다.
# 지금은 전부 기본 프로필을 쓰므로 어조가 같게 나온다.
LEVEL_ALERTS = [
    {
        "level": 1,
        "alert_id": "level1_worried",
        "text": "아빠 졸리면 쉬었다 가요.",
        "tone": "걱정",
        "needs_ref": "걱정하는 어조로 녹음한 참조 음성",
    },
    {
        "level": 2,
        "alert_id": "level2_whiny",
        "text": "졸지 말고 쉬었다 가라니까!",
        "tone": "투정",
        "needs_ref": "투정부리는 어조로 녹음한 참조 음성",
    },
    {
        "level": 3,
        "alert_id": "level3_urgent",
        "text": "아빠 일어나! 아빠! 아빠!",
        "tone": "급박",
        "needs_ref": "급박하게 외치는 어조로 녹음한 참조 음성",
    },
]


def synthesize(text: str, profile: dict, *, speed_factor: float = 1.0,
               fragment_interval: float = 0.3, split_method: str = "cut5") -> bytes:
    """GPT-SoVITS api_v2를 직접 호출해 raw int16 PCM을 받는다.

    tts_service.synthesize_stream을 쓰지 않는 이유: 그 함수는 load_model()로 api_v2
    프로세스를 자기가 띄우려 하는데, 컨테이너 안에서는 이미 uvicorn이 띄워놨기 때문에
    9880 포트 중복으로 막힌다. 여기서는 떠 있는 API를 그대로 호출한다."""
    params = {
        "text": text,
        "text_lang": "ko",
        "ref_audio_path": profile["ref_audio"],
        "prompt_text": profile["ref_text"],
        "prompt_lang": "ko",
        "text_split_method": split_method,
        "media_type": "raw",
        "streaming_mode": "true",
        "min_chunk_length": TTS_MIN_CHUNK_LENGTH,
        "overlap_length": TTS_OVERLAP_LENGTH,
        "speed_factor": speed_factor,
        "fragment_interval": fragment_interval,
    }
    chunks = []
    with requests.get(f"{BASE_URL}/tts", params=params, stream=True, timeout=180) as resp:
        resp.raise_for_status()
        for chunk in resp.iter_content(chunk_size=None):
            if chunk:
                chunks.append(chunk)
    return b"".join(chunks)


def save(pcm: bytes, path: Path) -> float:
    audio = np.frombuffer(pcm, dtype=np.int16)
    sf.write(str(path), audio, TTS_OUTPUT_SAMPLE_RATE)
    return len(audio) / TTS_OUTPUT_SAMPLE_RATE


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile-id", default=DEFAULT_VOICE_PROFILE_ID)
    parser.add_argument("--out-dir", default=None,
                        help="기본은 cached_alerts/level_preview/")
    args = parser.parse_args()

    profile = get_profile(args.profile_id)
    if profile is None:
        print(f"등록되지 않은 profile_id: {args.profile_id}")
        return 2

    out_dir = Path(args.out_dir) if args.out_dir else (CACHED_ALERTS_DIR / "level_preview")
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"화자 프로필: {args.profile_id} ({profile.get('speaker_name')})")
    print(f"참조 음성  : {profile['ref_audio']}")
    print(f"참조 텍스트: {profile['ref_text'].strip()}")
    print(f"출력       : {out_dir}\n")

    manifest = {}
    for entry in LEVEL_ALERTS:
        start = time.perf_counter()
        pcm = synthesize(entry["text"], profile)
        path = out_dir / f"{entry['alert_id']}.wav"
        duration = save(pcm, path)
        elapsed = time.perf_counter() - start
        print(f"[level {entry['level']}] {entry['tone']:>3} | {duration:4.2f}s 오디오 "
              f"({elapsed:4.1f}s 합성) | {entry['text']}")
        manifest[entry["alert_id"]] = {
            "level": entry["level"],
            "text": entry["text"],
            "intended_tone": entry["tone"],
            "needs_ref": entry["needs_ref"],
            "file": path.name,
            "duration_sec": round(duration, 2),
            "profile_id": args.profile_id,
            "tone_applied": False,  # 어조 전용 참조 음성이 아직 없음
        }

    # level 3은 "아빠 일어나! 아빠! 아빠!"처럼 느낌표로 3조각이 나서, 조각 사이 간격이
    # 그대로 들린다. 간격을 좁힌 변형도 같이 만들어 비교한다.
    urgent = next(e for e in LEVEL_ALERTS if e["level"] == 3)
    for interval in (0.1, 0.0):
        pcm = synthesize(urgent["text"], profile, fragment_interval=interval)
        path = out_dir / f"level3_urgent_gap{int(interval * 1000):03d}ms.wav"
        duration = save(pcm, path)
        print(f"[level 3 변형] fragment_interval={interval}s | {duration:4.2f}s | {path.name}")
        manifest[path.stem] = {
            "level": 3, "text": urgent["text"], "fragment_interval": interval,
            "file": path.name, "duration_sec": round(duration, 2),
            "profile_id": args.profile_id, "tone_applied": False,
        }

    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nmanifest: {out_dir / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
