"""`child_6849_v3` 학습 데이터 준비 — 정답 전사 + 최소 전처리.

## v2 가 실패한 이유

두 번의 측정으로 원인을 좁혔다.

**① 전사 오류 11%** — Whisper 자동 전사를 썼는데 AIHub 정답 라벨과 대조하니
598개 중 **68개가 완전히 틀렸다**(유사도 0.75 미만).

    텍스트 "안녕"                ↔  오디오 7초 "오늘은 여름방학을 하는 날이었다"
    텍스트 "한글자막 by 한효정"   ↔  오디오 6초 "엄마는 심하게 넘어져서…"
    텍스트 ""                    ↔  오디오 6초

`"한글자막 by 한효정"`, 빈 문자열은 전형적인 Whisper 환각이다. 2자 텍스트에 7초
semantic sequence 를 68번 학습하면 **텍스트 길이 ↔ 시퀀스 길이 대응이 깨진다.**
v2 에서 발화가 2.5초 → 1.7초로 불안정하게 짧아지고 저피크가 속출한 것과 맞물린다.

**② 앞뒤 무음 획일화** — v2 전처리는 앞 150ms / 뒤 300ms 로 **전부 고정**했다
(p10 도 p90 도 0.300). 고정 crop 은 silence removal 이 아니다.

다만 **발화가 잘린 흔적은 관찰되지 않았다.** 공식 slicer 기준(RMS −40dB)과 대조했을 때
20ms 이상 어긋난 파일이 0/598 이었다. 단 `abs(sample) > 0.01` 은 순간 진폭이고 RMS 는
창 에너지라 **같은 기준이 아니다** — "현재 검사법으로는 유의미한 clipping 이 관찰되지
않았다" 까지가 정확한 표현이고, 미세한 무성음 손실이 절대 없다고 단정할 수는 없다.
어쨌든 라벨 오류 68개에 비하면 우선순위가 훨씬 낮다.

## v3 방침

    전사    AIHub 정답 라벨 598개 (사람이 작성)
    무음    **상한만 둔다** — 앞 250ms / 뒤 400ms 를 넘으면 그만큼만 남긴다
    볼륨    피크 0.95 정규화만 (클리핑 방지, 정렬에 무해)
    필터    라벨이 비었거나 2자 미만인 것만 제외

### 무음을 "원본 그대로" 두지 않는 이유

처음엔 원본 분포(앞 0.256~1.891s)를 살려 semantic 길이 다양성을 유지하려 했는데
**이건 비약이었다.** semantic 에 필요한 다양성은 발화·문장 길이에서 오지, 앞에 붙은
침묵 길이에서 오지 않는다. `[1.8초 무음]+"안녕하세요"` 와 `[0.2초 무음]+"안녕하세요"`
는 semantic 측면에서 유익하게 다른 예시가 아니다.

게다가 **TTS 시작 지연이 이 서비스의 핵심 KPI** 다. 모델이 출력 앞에 긴 침묵을 붙이는
성향을 학습하면 정면으로 손해다. GPT-SoVITS 공식 전처리도 `max_sil_kept` 기본값을
500ms 로 두어 **무음을 적당히 남기되 보존하지는 않는다.**

그래서 v2 의 "고정"도, "원본 그대로"도 아닌 **상한**을 쓴다. 원래 짧은 무음은 그대로
두고(다양성 유지), 지나치게 긴 것만 깎는다(지연 방지). 발화가 안 잘린다는 검증이
있으므로 0 까지 빡빡하게 자르지 않고 여유를 남긴다.

원본은 노이즈 바닥 0.0000, 끝 클릭 중앙 0.011 로 이미 깨끗해서 그 외에는 손대지 않는다.

## 사용

    python scripts/prepare_child_6849_v3.py
      → voice_profiles/raw/child_6849_v3/*.wav
      → third_party/GPT-SoVITS/output/slicer_opt/child_6849_v3/*.wav
      → third_party/GPT-SoVITS/output/asr_opt/child_6849_v3/child_6849_v3.list  (정답 전사)

`.list` 를 직접 만들기 때문에 **ASR 단계를 건너뛴다** (8분 절약 + 오류 원천 제거).
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

AIHUB = Path(r"C:\Users\SSAFY\Downloads\011.한국어 아동 음성 데이터\01.데이터\2.Validation")
SRC_WAV = AIHUB / "원천데이터" / "VS_kor_free_01" / "kor_free"
SRC_LAB = AIHUB / "라벨링데이터" / "VL_kor_free_01" / "kor_free"
SPEAKER = "6849"
PROFILE = "child_6849_v3"

OUT_RAW = ROOT / "voice_profiles" / "raw" / PROFILE
OUT_SLICE = ROOT / "third_party" / "GPT-SoVITS" / "output" / "slicer_opt" / PROFILE
OUT_ASR = ROOT / "third_party" / "GPT-SoVITS" / "output" / "asr_opt" / PROFILE

TARGET_PEAK = 0.95
MIN_TEXT = 2         # 이보다 짧은 라벨은 버린다
MIN_SEC = 1.0

# 무음 **상한**. 고정이 아니라 상한이다 — 원래 짧으면 그대로 두고 긴 것만 깎는다.
#
#     40ms  → 40ms      (그대로)
#     800ms → 100ms     (상한 적용)
#
# 앞을 100ms 까지 낮춘 이유. 원본 앞무음이 p10 0.256s 라 상한을 250ms 로 두면 90% 이상이
# 223~250ms 에 몰려, 모델이 "발화 전 0.25초 쉼" 을 배울 조건이 된다. TTS 시작 지연이
# 이 서비스의 핵심 KPI 이므로 그 성향은 필요 없다.
#
# 다만 실측상 **학습 앞무음이 출력에 그대로 이어지지는 않는다** (같은 계열에서
# 학습 0.461s → 출력 0.141s, 비율 0.31). 그래서 100ms 로 낮춘다고 시작이 그만큼
# 빨라진다는 보장은 없다. 대신 비용도 0 이라 (앞 침묵은 semantic 에 기여하지 않고
# 100ms 면 발화 시작 여유로 충분) 손해 없는 선택으로 적용한다.
#
# 뒤는 종결 여운이 학습돼야 해서 더 준다. 원본이 0.089~1.284s 로 다양한데 400ms 상한이면
# 32% 는 상한에 안 걸려 원본 분포가 남는다 (v2 는 300ms 로 **고정**해 분산이 0 이었다).
# 공식 slicer 의 max_sil_kept 기본 500ms 와 같은 취지.
MAX_LEAD_MS = 100
MAX_TAIL_MS = 400
SILENCE_TH = 0.01    # 발화 경계 탐지 임계 (RMS 가 아니라 순간 진폭 — 주석 참고)


def main() -> int:
    # ① 정답 전사 로드 (원본 파일명 → LabelText)
    gt: dict[str, str] = {}
    for day in sorted(SRC_LAB.iterdir()):
        d = day / SPEAKER
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            j = json.loads(f.read_text(encoding="utf-8"))
            gt[j["File"]["FileName"]] = j["Transcription"]["LabelText"].strip()
    if not gt:
        print(f"정답 라벨을 찾지 못했습니다: {SRC_LAB}")
        return 1

    wavs = []
    for day in sorted(SRC_WAV.iterdir()):
        d = day / SPEAKER
        if d.is_dir():
            wavs += sorted(d.glob("*.wav"))
    print(f"원본 wav {len(wavs)}개 / 정답 라벨 {len(gt)}개\n")

    for p in (OUT_RAW, OUT_SLICE, OUT_ASR):
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True, exist_ok=True)

    lines, kept, skipped = [], 0, {"라벨없음": 0, "라벨짧음": 0, "너무짧음": 0, "무음": 0}
    dur_total = 0.0
    for f in wavs:
        text = gt.get(f.name, "").strip()
        if not text:
            skipped["라벨없음"] += 1
            continue
        if len(text) < MIN_TEXT:
            skipped["라벨짧음"] += 1
            continue
        a, sr = sf.read(str(f))
        if a.ndim > 1:
            a = a.mean(axis=1)
        a = a.astype(np.float32)
        if len(a) / sr < MIN_SEC:
            skipped["너무짧음"] += 1
            continue
        pk = float(np.abs(a).max())
        if pk < 1e-4:
            skipped["무음"] += 1
            continue
        # 무음에 **상한만** 건다. 원래 짧은 것은 그대로 둔다 (v2 의 고정과 다른 점).
        an = a / pk
        nz = np.where(np.abs(an) > SILENCE_TH)[0]
        if len(nz):
            lead_cap = int(sr * MAX_LEAD_MS / 1000)
            tail_cap = int(sr * MAX_TAIL_MS / 1000)
            s = max(0, nz[0] - lead_cap)          # 앞 무음이 상한보다 짧으면 s=0 → 그대로
            e = min(len(a), nz[-1] + 1 + tail_cap)
            a = a[s:e]
            pk = float(np.abs(a).max()) or pk
        out = a / pk * TARGET_PEAK
        name = f"{PROFILE}_{kept:04d}.wav"
        sf.write(str(OUT_RAW / name), out, sr, subtype="PCM_16")
        sf.write(str(OUT_SLICE / name), out, sr, subtype="PCM_16")
        lines.append(f"{OUT_SLICE / name}|{PROFILE}|KO|{text}")
        dur_total += len(out) / sr
        kept += 1

    (OUT_ASR / f"{PROFILE}.list").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"채택 {kept}개 / {dur_total/60:.1f}분")
    for k, v in skipped.items():
        if v:
            print(f"  제외 {k}: {v}개")
    print(f"\n  정리본  : {OUT_RAW}")
    print(f"  학습입력: {OUT_SLICE}")
    print(f"  전사    : {OUT_ASR / f'{PROFILE}.list'}  (정답 라벨, ASR 불필요)")

    # 검증 — 무음이 원본 분포를 유지하는지가 이번 변경의 핵심
    import statistics as st
    S = sorted(OUT_RAW.glob("*.wav"))[:250]
    L, T, D = [], [], []
    for f in S:
        a, sr = sf.read(str(f))
        a = a.astype(np.float32); an = a / (np.abs(a).max() or 1)
        nz = np.where(np.abs(an) > 0.01)[0]
        if not len(nz):
            continue
        L.append(nz[0] / sr); T.append((len(an) - 1 - nz[-1]) / sr); D.append(len(a) / sr)
    print(f"\n검증 (앞 {len(D)}개)")
    print(f"  길이     중앙 {st.median(D):.2f}s")
    print(f"  앞무음   중앙 {st.median(L):.3f}s   p10 {np.percentile(L,10):.3f}  p90 {np.percentile(L,90):.3f}"
          f"   최대 {max(L):.3f}  (상한 {MAX_LEAD_MS/1000:.3f})")
    print(f"  뒤무음   중앙 {st.median(T):.3f}s   p10 {np.percentile(T,10):.3f}  p90 {np.percentile(T,90):.3f}"
          f"   최대 {max(T):.3f}  (상한 {MAX_TAIL_MS/1000:.3f})")
    lead_ok = max(L) <= MAX_LEAD_MS / 1000 + 0.02
    tail_ok = max(T) <= MAX_TAIL_MS / 1000 + 0.02
    print(f"\n  상한 준수     앞 {'OK' if lead_ok else '초과 ←'} / 뒤 {'OK' if tail_ok else '초과 ←'}")

    # 앞무음이 거의 균일해지는 건 **정상이고 의도한 것**이다. 원본 앞무음이 p10 0.256s 라
    # 상한 250ms 를 걸면 90% 이상이 상한에 걸린다. 앞 침묵의 다양성은 semantic 에
    # 기여하지 않고 TTS 시작 지연만 늘리므로 일부러 균일하게 만든다.
    #
    # 반면 **뒤무음은 분산이 남아야** 한다. 원본이 0.089~1.284s 로 다양한데 상한 400ms 를
    # 걸면 짧은 것들(0.089~0.4)은 그대로 보존된다. 여기까지 한 값으로 뭉개지면
    # v2 처럼 "특정 종료 패턴"만 학습시킬 위험이 있다.
    tail_spread = np.percentile(T, 90) - np.percentile(T, 10)
    print(f"  앞무음        중앙 {st.median(L):.3f}s — 상한에 수렴 (의도됨, 시작 지연 억제)")
    print(f"  뒤무음 분산   {tail_spread:.3f}s  "
          f"{'OK (종결 다양성 유지)' if tail_spread > 0.05 else '← 뭉개짐, 상한을 늘릴 것'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
