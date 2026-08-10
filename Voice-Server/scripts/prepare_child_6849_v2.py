"""`child_6849` 원본 598개(66.4분)를 GPT-SoVITS 학습용으로 정리한다.

## 배경

현재 프로필은 **91.4초 한 덩어리**로 학습됐다. AIHub 011(540) 에서 같은 화자의 원본을
찾았다 — 598개 / 66.4분으로 **44배**다.

    2.Validation / 원천데이터 / VS_kor_free_01 / kor_free / {2022-01-11, 2022-01-13} / 6849

음색차 0.113 (원본 91초 **내부** 구간 편차 0.16~0.77 보다 작다) 이라 같은 화자가 맞다.

## 전처리 방침 — 598개 전수 측정에 근거

측정값:

    길이     중앙 6.14s  (5.12 ~ 8.19, 최대 13.3)
    앞 무음  중앙 1.15s  (최대 3.61)      ← 길다. 정리한다
    뒤 무음  중앙 0.60s
    피크     중앙 0.880  (0.836 ~ 1.000)  ← 1.000 은 클리핑 위험
    끝 클릭  중앙 0.011  (>0.10 은 1/598) ← 거의 안 잘려 있다
    노이즈   0.0000                        ← 디노이징 불필요

하는 것

  · **앞 무음을 150ms 로** — 중앙 1.15초를 그대로 두면 "말 전 긴 침묵" 을 배운다.
  · **뒤 무음을 300ms 로** — 0 으로 만들지 않는다. **종결 여운이 학습돼야** 지금 겪는
    끝음 잘림이 고쳐진다. 이게 이번 재학습의 핵심이다.
  · **피크 0.95 정규화** — 1.000 짜리의 클리핑을 막고 음량을 고르게 한다.

안 하는 것

  · 디노이징 — 노이즈 바닥이 0.0000 이다. 걸면 손상만 된다.
  · 슬라이싱 — 이미 발화 단위(5~8초)다. `_slice_audio` 를 태우면 문장이 쪼개진다.
    그래서 이 스크립트 결과를 **슬라이스 출력 디렉터리에 직접** 넣고 ASR 부터 태운다.
  · 리샘플링 — 16kHz 그대로. GPT-SoVITS 전처리가 내부에서 32k 로 올린다.

## 사용

    python scripts/prepare_child_6849_v2.py
      → voice_profiles/raw/child_6849_v2/*.wav        (정리본, 재사용/재현용)
      → third_party/GPT-SoVITS/output/slicer_opt/child_6849_v2/*.wav  (학습 입력)

원본은 건드리지 않는다 — 전처리 방침을 바꿔 다시 만들 수 있어야 한다.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

SRC_ROOT = Path(r"C:\Users\SSAFY\Downloads\011.한국어 아동 음성 데이터"
                r"\01.데이터\2.Validation\원천데이터\VS_kor_free_01\kor_free")
SPEAKER = "6849"
PROFILE = "child_6849_v2"

OUT_RAW = ROOT / "voice_profiles" / "raw" / PROFILE
OUT_SLICE = ROOT / "third_party" / "GPT-SoVITS" / "output" / "slicer_opt" / PROFILE

LEAD_MS = 150      # 앞 무음 남길 길이
TAIL_MS = 300      # 뒤 무음 남길 길이 (종결 여운 학습용 — 0 으로 만들지 말 것)
TARGET_PEAK = 0.95
SILENCE_TH = 0.01  # 정규화 기준 이 값을 넘으면 소리로 본다


def trim_and_normalize(a: np.ndarray, sr: int):
    """앞뒤 무음을 규격화하고 피크를 맞춘다. 실패하면 None."""
    if a.ndim > 1:
        a = a.mean(axis=1)
    a = a.astype(np.float32)
    pk = float(np.abs(a).max())
    if pk < 1e-6:
        return None
    nz = np.where(np.abs(a / pk) > SILENCE_TH)[0]
    if len(nz) == 0:
        return None
    lead, tail = int(sr * LEAD_MS / 1000), int(sr * TAIL_MS / 1000)
    s = max(0, nz[0] - lead)
    e = min(len(a), nz[-1] + 1 + tail)
    seg = a[s:e]
    # 뒤 무음이 모자라면 진짜 무음을 덧대서 300ms 를 채운다
    have = len(seg) - (nz[-1] - s + 1)
    if have < tail:
        seg = np.concatenate([seg, np.zeros(tail - have, dtype=np.float32)])
    return seg / (np.abs(seg).max() or 1.0) * TARGET_PEAK


def main() -> int:
    files = []
    for day in sorted(SRC_ROOT.iterdir()):
        d = day / SPEAKER
        if d.is_dir():
            files += sorted(d.glob("*.wav"))
    if not files:
        print(f"원본을 찾지 못했습니다: {SRC_ROOT}")
        return 1

    for p in (OUT_RAW, OUT_SLICE):
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True, exist_ok=True)

    kept = skipped = 0
    dur_before = dur_after = 0.0
    for f in files:
        a, sr = sf.read(str(f))
        dur_before += (len(a) / sr)
        out = trim_and_normalize(a, sr)
        if out is None or len(out) / sr < 1.0:
            skipped += 1
            continue
        dur_after += len(out) / sr
        name = f"{PROFILE}_{kept:04d}.wav"
        sf.write(str(OUT_RAW / name), out, sr, subtype="PCM_16")
        sf.write(str(OUT_SLICE / name), out, sr, subtype="PCM_16")
        kept += 1

    print(f"원본 {len(files)}개 / {dur_before/60:.1f}분")
    print(f"정리 {kept}개 / {dur_after/60:.1f}분   (건너뜀 {skipped}개)")
    print(f"  앞 무음 {LEAD_MS}ms · 뒤 무음 {TAIL_MS}ms · 피크 {TARGET_PEAK}")
    print(f"\n  정리본  : {OUT_RAW}")
    print(f"  학습입력: {OUT_SLICE}")

    # 결과 검증 — 종결이 살아 있는지가 이번 작업의 핵심이라 여기서 확인한다
    S = sorted(OUT_RAW.glob("*.wav"))
    import statistics as st
    D, C, T = [], [], []
    for f in S[:200]:
        a, sr = sf.read(str(f))
        a = a.astype(np.float32); pk = np.abs(a).max() or 1
        an = a / pk
        nz = np.where(np.abs(an) > SILENCE_TH)[0]
        D.append(len(a) / sr)
        C.append(float(abs(an[nz[-1]])))
        T.append((len(an) - 1 - nz[-1]) / sr)
    print(f"\n검증 (앞 200개)")
    print(f"  길이     중앙 {st.median(D):.2f}s")
    print(f"  뒤 무음  중앙 {st.median(T):.3f}s   (목표 {TAIL_MS/1000:.3f})")
    print(f"  끝 클릭  중앙 {st.median(C):.4f}   >0.10 인 것 {sum(1 for c in C if c > 0.10)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
