"""캐시된 고정 문구를 **현재 화자로** 다시 합성해 귀로 검수한다.

## 왜 필요한가

`cached_alerts/interventions/` 의 26개는 전부 `child_6849`(재학습 전 화자)로 만든 것이다.
`.env` 의 화자를 바꿔도 캐시는 그대로 나가므로, 개입 턴만 옛 목소리가 섞인다.
캐시를 갈아끼우기 **전에** 새 화자로 뽑아 들어보는 것이 이 스크립트다.

여기서는 캐시를 건드리지 않는다 — 검수 폴더에만 쓴다.
승인 후 실제 교체는 `scripts/generate_intervention_cache.py` 다.

## 어떻게 고르나

같은 문구를 N번 합성한다(서버 경로에는 seed 고정이 없어 매번 다르다).
합성 실패·끊김을 걸러 **가장 나은 하나**를 남긴다.

    저피크    피크 < TTS_MIN_PEAK          → 거의 무음. 서버도 이걸로 재시도한다
    너무짧음  초/자 < TTS_MIN_SEC_PER_CHAR → 중간에 끊긴 것
    끝클릭    마지막 샘플 / 피크           → 0 으로 안 내려가고 잘린 것. **딸깍 소리로 들린다**

끝클릭을 주 기준으로 삼는다. 평균 진폭으로 재는 방식은 실제로 들리는 끊김과
맞지 않았다(2026-08-09, 사용자가 고른 샘플이 그 지표에서는 최악이었다).

## 사용

    # 서버가 /ready 상태여야 한다 (9880 을 직접 호출한다)
    .venv\\Scripts\\python.exe scripts/make_template_samples.py
    .venv\\Scripts\\python.exe scripts/make_template_samples.py --tries 8
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.stdout.reconfigure(encoding="utf-8")


def _load_dotenv() -> None:
    """server.config 를 import 하기 전에 .env 를 주입한다.

    config.py 는 dotenv 를 읽지 않는다. 이게 없으면 기본값 화자(minjae, 성인 남성)로
    합성된다 — 2026-08-05 에 실제로 그렇게 캐시를 만들어 다시 뽑아야 했다."""
    env = REPO / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()

import requests  # noqa: E402
import soundfile as sf  # noqa: E402

from server.config import (  # noqa: E402
    DEFAULT_VOICE_PROFILE_ID,
    TTS_API_HOST,
    TTS_API_PORT,
    TTS_MIN_CHUNK_LENGTH,
    TTS_MIN_PEAK,
    TTS_MIN_SEC_PER_CHAR,
    TTS_OUTPUT_SAMPLE_RATE,
    TTS_OVERLAP_LENGTH,
)
from server.text_postprocess import postprocess_for_tts  # noqa: E402
from server.voice_profile import get_profile  # noqa: E402

BASE_URL = f"http://{TTS_API_HOST}:{TTS_API_PORT}"
OUT = REPO.parent / "템플릿_샘플"
LEVEL_MANIFEST = REPO / "cached_alerts" / "level_alerts" / "manifest.json"


def collect() -> list:
    """(파일명, 라벨, 문장). 파일명은 ASCII — 전달 도구가 한글 경로에서 깨진다."""
    from scripts.generate_intervention_cache import collect_static_texts

    items = [(label.replace("/", "_"), label, text) for label, text in collect_static_texts()]
    # 비전센서 단계별 경고음. 문구는 매니페스트가 정답이다 — 생성 스크립트 쪽
    # LEVEL_ALERTS 상수는 3단계가 옛 문구("아빠 일어나! 아빠! 아빠!")로 남아 있다.
    if LEVEL_MANIFEST.exists():
        lv = json.loads(LEVEL_MANIFEST.read_text(encoding="utf-8"))
        for k, v in lv.items():
            if isinstance(v, dict) and v.get("text"):
                items.append((k, f"LEVEL_ALERT/{k}", v["text"]))
    return items


def synthesize(text: str, profile: dict, fragment_interval: float = 0.3) -> bytes:
    """서버 경로(tts_service.synthesize_stream)와 같은 파라미터로 합성한다."""
    params = {
        "text": text, "text_lang": "ko",
        "ref_audio_path": profile["ref_audio"],
        "prompt_text": profile["ref_text"], "prompt_lang": "ko",
        "text_split_method": "cut5", "media_type": "raw", "streaming_mode": "true",
        "min_chunk_length": TTS_MIN_CHUNK_LENGTH, "overlap_length": TTS_OVERLAP_LENGTH,
        "speed_factor": 1.0, "fragment_interval": fragment_interval,
    }
    chunks = []
    with requests.get(f"{BASE_URL}/tts", params=params, stream=True, timeout=180) as r:
        r.raise_for_status()
        for c in r.iter_content(chunk_size=None):
            if c:
                chunks.append(c)
    return b"".join(chunks)


def score(pcm: bytes, text: str) -> dict:
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    if a.size == 0:
        return dict(ok=False, why="빈 출력", peak=0.0, dur=0.0, click=1.0, lead=0.0)
    peak = float(np.abs(a).max())
    dur = len(a) / TTS_OUTPUT_SAMPLE_RATE
    an = a / (peak or 1)
    nz = np.where(np.abs(an) > 0.01)[0]
    lead = float(nz[0] / TTS_OUTPUT_SAMPLE_RATE) if len(nz) else 0.0
    # 끝에서 0 으로 안 내려간 채 잘리면 딸깍 소리가 난다. 마지막 샘플이 그 지표다.
    click = float(abs(a[-1]) / (peak or 1))
    why = ""
    if peak < TTS_MIN_PEAK:
        why = f"저피크 {peak:.2f}"
    elif len(text) >= 5 and dur < len(text) * TTS_MIN_SEC_PER_CHAR:
        why = f"너무짧음 {dur:.2f}s"
    return dict(ok=not why, why=why, peak=peak, dur=dur, click=click, lead=lead)


def main() -> int:
    ap = argparse.ArgumentParser(description="고정 문구를 현재 화자로 재합성해 검수")
    ap.add_argument("--tries", type=int, default=5, help="문구당 후보 수")
    args = ap.parse_args()

    profile = get_profile(DEFAULT_VOICE_PROFILE_ID)
    if profile is None:
        print(f"화자 프로필을 찾을 수 없습니다: {DEFAULT_VOICE_PROFILE_ID}")
        return 1
    try:
        requests.get(f"{BASE_URL}/tts", params={"text": "", "text_lang": "ko"}, timeout=5)
    except requests.RequestException:
        print(f"TTS({BASE_URL})에 연결할 수 없습니다. 서버를 먼저 띄우세요.")
        return 1

    items = collect()
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.wav"):
        old.unlink()
    print(f"화자 {DEFAULT_VOICE_PROFILE_ID}  |  문구 {len(items)}개 × 후보 {args.tries}")
    print(f"참조 {Path(profile['ref_audio']).name}  {profile['ref_text'].strip()!r}\n")
    print(f"{'라벨':38}{'길이':>7}{'피크':>6}{'끝클릭':>7}{'실패':>5}  문장")

    kept, dropped, t0 = [], [], time.perf_counter()
    for name, label, text in items:
        tts_text = postprocess_for_tts(text)
        if not tts_text.strip():
            continue
        # 3단계 경고는 다급함을 살리려고 조각 간격을 없앤 채로 캐시돼 있다.
        fi = 0.0 if name == "level3_urgent" else 0.3
        cands = []
        for _ in range(args.tries):
            pcm = synthesize(tts_text, profile, fi)
            cands.append((score(pcm, tts_text), pcm))
        good = [c for c in cands if c[0]["ok"]]
        nfail = len(cands) - len(good)
        if not good:
            dropped.append((label, tts_text, cands[0][0]["why"]))
            print(f"  {label:36}{'':>7}{'':>6}{'':>7}{nfail:>3}/{args.tries}"
                  f"  ✗ 전부 실패 — {cands[0][0]['why']}  {tts_text}")
            continue
        good.sort(key=lambda c: c[0]["click"])          # 끊김이 가장 적은 것
        s, pcm = good[0]
        a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16)
        sf.write(str(OUT / f"{name}.wav"), a, TTS_OUTPUT_SAMPLE_RATE, subtype="PCM_16")
        kept.append((name, label, tts_text, s, nfail))
        mark = "  ← 끝 끊김" if s["click"] > 0.05 else ""
        print(f"  {label:36}{s['dur']:>6.2f}s{s['peak']:>6.2f}{s['click']:>7.3f}"
              f"{nfail:>3}/{args.tries}  {tts_text}{mark}")

    print(f"\n{'='*70}")
    print(f"저장 {len(kept)}개 → {OUT}")
    if dropped:
        print(f"제외 {len(dropped)}개 (후보 {args.tries}개가 전부 실패):")
        for label, text, why in dropped:
            print(f"  {label:36} {why:14} {text}")
    clicky = [k for k in kept if k[3]["click"] > 0.05]
    if clicky:
        print(f"\n끝이 잘린 느낌이 남은 것 {len(clicky)}개 — 들어보고 판단하세요:")
        for name, label, text, s, _ in clicky:
            print(f"  {label:36} 끝클릭 {s['click']:.3f}  {text}")
    tot = sum(k[4] for k in kept) + len(dropped) * args.tries
    print(f"\n합성 실패율 {tot}/{len(items)*args.tries} "
          f"({tot/max(1,len(items)*args.tries)*100:.0f}%) · 소요 {(time.perf_counter()-t0)/60:.1f}분")
    print("\n캐시 교체는 승인 후: scripts/generate_intervention_cache.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
