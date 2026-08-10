"""개입 경고 / 휴게소 안내의 **고정 문장**을 사전 합성해 캐시로 저장한다.

## 무엇을 캐싱하는가

문장 문자열이 고정인 것만 넣는다. 캐시 키는 최종 문장 전체이므로(server/audio_cache.py)
이름·ETA가 들어가는 동적 문장은 자동으로 미적중이 되어 런타임 TTS로 떨어진다.

  2차 DIRECT_REMINDER            일반 5 + 부인 3 = 8    ← 완전 고정
  3차 STRONG_REST_RECOMMENDATION 일반 5 + 부인 3 = 8    ← 완전 고정
  4차 REST_STOP_GUIDANCE          (8) + "가까운 쉼터로 안내할게." = 8
      → rest_area 를 못 쓰는 경우(방향 미확인/stale/available=false)의 조합만 고정이다.
        이름·ETA가 붙는 정상 케이스는 매번 달라져 캐싱 대상이 아니다.
  rest_stop_alert 이름 없는 변형   2                    ← 고정

## 서버를 띄운 채로 실행한다

tts_service.load_model()을 쓰지 않고 이미 떠 있는 api_v2(9880)를 직접 호출한다.
tts_service는 자기가 프로세스를 띄우려 해서 포트 중복으로 막힌다
(generate_level_alerts_temp.py와 같은 이유·같은 방식).

사용:
  # 서버가 /ready 상태여야 한다
  .venv\\Scripts\\python.exe scripts/generate_intervention_cache.py
"""

import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def _load_dotenv() -> None:
    """server.config 를 import 하기 **전에** .env 를 환경변수로 주입한다.

    config.py 는 os.getenv 만 쓰고 dotenv 를 로드하지 않는다(로컬 실행은
    scripts/start-server.ps1 이 주입한다). 이 스크립트를 그냥 실행하면 .env 가 안 읽혀
    **config 기본값 화자(minjae, 성인 남성)로 캐시가 합성된다** — 2026-08-05에 실제로
    그렇게 만들어 아이 목소리(child_6849) 캐시를 다시 생성해야 했다."""
    env_path = REPO / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        os.environ.setdefault(name.strip(), value.strip())


_load_dotenv()

import requests  # noqa: E402

from server.audio_cache import CACHE_DIR, MANIFEST_PATH, text_key  # noqa: E402
from server.config import (  # noqa: E402
    DEFAULT_VOICE_PROFILE_ID,
    TTS_API_HOST,
    TTS_API_PORT,
    TTS_MIN_CHUNK_LENGTH,
    TTS_OUTPUT_SAMPLE_RATE,
    TTS_OVERLAP_LENGTH,
)
from server.context_render import (  # noqa: E402
    _ALERT_NO_NAME,
    _INTERVENTION_POOL,
    _INTERVENTION_POOL_DENY,
)
from server.text_postprocess import postprocess_for_tts  # noqa: E402
from server.voice_profile import get_profile  # noqa: E402

BASE_URL = f"http://{TTS_API_HOST}:{TTS_API_PORT}"
# rest_area를 쓸 수 없을 때 REST_STOP_GUIDANCE 뒤에 붙는 고정 접미사
# (context_render.build_rest_stop_suffix의 usable=False 분기와 같은 문자열이어야 한다).
NO_NAME_SUFFIX = "가까운 쉼터로 안내할게."


def collect_static_texts() -> list:
    """캐싱 대상 고정 문장 목록. (라벨, 최종 문장) 쌍."""
    out = []
    for action, pool in _INTERVENTION_POOL.items():
        for i, t in enumerate(pool):
            if action == "REST_STOP_GUIDANCE":
                # 이름 없는 경우의 조합만 고정이다
                out.append((f"{action}/plain/{i}", f"{t} {NO_NAME_SUFFIX}"))
            else:
                out.append((f"{action}/plain/{i}", t))
    for action, pool in _INTERVENTION_POOL_DENY.items():
        for i, t in enumerate(pool):
            if action == "REST_STOP_GUIDANCE":
                out.append((f"{action}/deny/{i}", f"{t} {NO_NAME_SUFFIX}"))
            else:
                out.append((f"{action}/deny/{i}", t))
    for i, t in enumerate(_ALERT_NO_NAME):
        out.append((f"REST_STOP_ALERT/noname/{i}", t))
    return out


def synthesize(text: str, profile: dict) -> bytes:
    params = {
        "text": text, "text_lang": "ko",
        "ref_audio_path": profile["ref_audio"],
        "prompt_text": profile["ref_text"], "prompt_lang": "ko",
        "text_split_method": "cut5", "media_type": "raw", "streaming_mode": "true",
        "min_chunk_length": TTS_MIN_CHUNK_LENGTH, "overlap_length": TTS_OVERLAP_LENGTH,
        "speed_factor": 1.0,
    }
    chunks = []
    with requests.get(f"{BASE_URL}/tts", params=params, stream=True, timeout=180) as r:
        r.raise_for_status()
        for c in r.iter_content(chunk_size=None):
            if c:
                chunks.append(c)
    return b"".join(chunks)


def main() -> None:
    profile = get_profile(DEFAULT_VOICE_PROFILE_ID)
    if profile is None:
        raise SystemExit(f"화자 프로필을 찾을 수 없습니다: {DEFAULT_VOICE_PROFILE_ID}")
    try:
        requests.get(f"{BASE_URL}/tts", params={"text": "", "text_lang": "ko"}, timeout=5)
    except requests.RequestException:
        raise SystemExit(
            f"GPT-SoVITS API({BASE_URL})에 연결할 수 없습니다. "
            "서버를 먼저 띄우고 /ready 를 확인하세요."
        )

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    items = collect_static_texts()
    print(f"화자: {DEFAULT_VOICE_PROFILE_ID}  |  대상 고정 문장 {len(items)}개\n")

    manifest = {}
    total_bytes = 0
    for n, (label, text) in enumerate(items, 1):
        tts_text = postprocess_for_tts(text)
        if not tts_text.strip():
            print(f"  [{n:2}/{len(items)}] 건너뜀(후처리 후 빈 문장): {text!r}")
            continue
        t0 = time.perf_counter()
        pcm = synthesize(tts_text, profile)
        took = time.perf_counter() - t0
        key = text_key(tts_text)
        fname = f"{key}.pcm"
        (CACHE_DIR / fname).write_bytes(pcm)
        manifest[key] = {
            "file": fname, "text": tts_text, "label": label,
            "sample_rate": TTS_OUTPUT_SAMPLE_RATE, "channels": 1,
            "sample_format": "s16le", "bytes": len(pcm),
            "duration_sec": round(len(pcm) / 2 / TTS_OUTPUT_SAMPLE_RATE, 2),
            "profile_id": DEFAULT_VOICE_PROFILE_ID,
        }
        total_bytes += len(pcm)
        print(f"  [{n:2}/{len(items)}] {took:4.1f}s  "
              f"{manifest[key]['duration_sec']:4.2f}s  {label:34} {tts_text}")

    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    print(f"\n저장 {len(manifest)}개 / {total_bytes / 1024 / 1024:.1f} MB → {CACHE_DIR}")
    print(f"manifest: {MANIFEST_PATH.name}")
    print("\n⚠ 문구 풀을 고치면 캐시 키가 달라져 미적중이 된다(옛 오디오가 나가지 않는다).")
    print("  풀 수정 후에는 이 스크립트를 다시 돌릴 것.")


if __name__ == "__main__":
    main()
