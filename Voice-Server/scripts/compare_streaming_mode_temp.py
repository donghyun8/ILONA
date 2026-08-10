"""GPT-SoVITS streaming_mode 0~3 실측 비교 (임시 검증용).

api_v2의 streaming_mode 의미(소스 확인):
    0 : 비스트리밍
    1 / true : return_fragment=True — **텍스트 조각 단위**로 반환.
               한 턴에 한 문장이면 조각이 1개라 청크도 1개 → 사실상 비스트리밍
    2 : 진짜 청크 스트리밍 (Medium Quality, Slow response)
    3 : 진짜 청크 스트리밍 + fixed_length_chunk (Lower Quality, Faster response)

    docker exec ilona-voice-ai python scripts/compare_streaming_mode_temp.py
"""

import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import (  # noqa: E402
    DEFAULT_VOICE_PROFILE_ID,
    TTS_API_HOST,
    TTS_API_PORT,
    TTS_MIN_CHUNK_LENGTH,
    TTS_OUTPUT_SAMPLE_RATE,
    TTS_OVERLAP_LENGTH,
)
from server.voice_profile import get_profile  # noqa: E402

BASE_URL = f"http://{TTS_API_HOST}:{TTS_API_PORT}"
TEXT = "알겠어, 졸리면 다음 휴게소에서 좀 쉬었다 가자."


def run(mode, profile) -> dict:
    params = {
        "text": TEXT, "text_lang": "ko",
        "ref_audio_path": profile["ref_audio"], "prompt_text": profile["ref_text"],
        "prompt_lang": "ko", "text_split_method": "cut5", "media_type": "raw",
        "streaming_mode": mode,
        "min_chunk_length": TTS_MIN_CHUNK_LENGTH, "overlap_length": TTS_OVERLAP_LENGTH,
    }
    start = time.perf_counter()
    first_at = None
    n, total = 0, 0
    with requests.get(f"{BASE_URL}/tts", params=params, stream=True, timeout=180) as resp:
        resp.raise_for_status()
        for chunk in resp.iter_content(chunk_size=None):
            if not chunk:
                continue
            if first_at is None:
                first_at = time.perf_counter()
            n += 1
            total += len(chunk)
    end = time.perf_counter()
    return {
        "mode": mode,
        "first_ms": (first_at - start) * 1000 if first_at else None,
        "total_ms": (end - start) * 1000,
        "chunks": n,
        "bytes": total,
        "audio_sec": total / 2 / TTS_OUTPUT_SAMPLE_RATE,
    }


def main() -> int:
    profile = get_profile(DEFAULT_VOICE_PROFILE_ID)
    print(f"문구: {TEXT}\n")
    print(f"{'mode':>6} {'첫 청크':>10} {'전체':>10} {'청크수':>7} {'오디오':>8}  {'스트리밍 여유':>12}")
    print("-" * 66)
    rows = []
    for mode in ("true", 2, 3):
        r = run(mode, profile)
        rows.append(r)
        gap = r["total_ms"] - (r["first_ms"] or 0)
        print(f"{str(mode):>6} {r['first_ms']:9.0f}ms {r['total_ms']:9.0f}ms "
              f"{r['chunks']:7d} {r['audio_sec']:7.2f}s {gap:11.0f}ms")
    print("\n'스트리밍 여유' = 첫 청크 이후에도 계속 흘러나온 시간 = 출력 스트리밍으로 벌 수 있는 구간")
    return 0


if __name__ == "__main__":
    sys.exit(main())
