"""AIHub 아동 음성 원천 tar 에서 `child_6849` 와 같은 화자를 찾는다.

## 왜 이게 필요한가

`voice_profiles/raw/child_6849.wav` 는 91.4초짜리 한 덩어리인데, 이 데이터셋의 개별
발화는 몇 초짜리다. 즉 **누군가 여러 발화를 골라 이어붙이고 `6849` 라는 이름을 붙였다.**
그 번호는 데이터셋 화자 ID 가 아니다 — 화자 폴더는 `0000`~`9052` 4자리인데 `6849` 가
없고, tar 목록에서 검색된 124건은 전부 발화 ID 안의 우연한 일치였다.

그래서 **음색으로 역추적**한다. 원본과 같은 사람이면 F0·스펙트럼 특성이 가깝다.

## 지표

같은 화자라도 발화마다 상당히 흔들린다 (원본 91초 안에서도 F0 317~432Hz, 1.36배).
그래서 화자별로 **여러 발화의 중앙값**을 내서 비교한다.

  F0        음높이. 아동 300~450Hz. 가장 강한 신호.
  중심주파수 음색의 밝기.
  고역비     3kHz 이상 비율. 발음 선명도.

세 값을 원본 대비 상대오차로 더해 거리로 쓴다 (`_distance`). 작을수록 같은 화자.

## 사용

    # tar 를 풀지 않고 스트리밍으로 훑는다 (10GB 를 디스크에 두 번 쓰지 않으려고)
    python scripts/find_speaker_by_timbre.py --tar "경로/VS_kor_free_01.tar" --top 15

    # 이미 풀어놨으면
    python scripts/find_speaker_by_timbre.py --dir "경로/kor_free" --top 15

찾은 화자 폴더를 그대로 GPT-SoVITS 재학습에 쓰면 된다. 전사는 라벨 tar 대신
faster-whisper large-v3 로 만들어도 된다 (이미 이 프로젝트에 있다).
"""

from __future__ import annotations

import argparse
import io
import sys
import tarfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf

sys.stdout.reconfigure(encoding="utf-8")

#: 화자당 이만큼만 재면 충분하다. 더 봐도 중앙값이 거의 안 변한다.
MAX_PER_SPEAKER = 12
#: 이보다 짧은 발화는 F0 추정이 불안정해서 건너뛴다.
MIN_SEC = 1.0


def timbre(a: np.ndarray, sr: int):
    """(F0, 스펙트럼중심, 고역비). 유성음 구간만 본다."""
    a = a.astype(np.float32)
    pk = np.abs(a).max()
    if pk < 1e-6:
        return None
    a = a / pk
    a = a[np.abs(a) > 0.02]
    if len(a) < sr // 3:
        return None
    f0s = []
    hop, win = int(sr * 0.03), int(sr * 0.06)
    for i in range(0, len(a) - win, hop):
        w = a[i:i + win] * np.hanning(win)
        c = np.correlate(w, w, mode="full")[win - 1:]
        lo, hi = int(sr / 500), int(sr / 80)
        if hi >= len(c):
            continue
        k = int(np.argmax(c[lo:hi])) + lo
        if c[k] > 0.3 * c[0]:
            f0s.append(sr / k)
    if not f0s:
        return None
    S = np.abs(np.fft.rfft(a * np.hanning(len(a))))
    f = np.fft.rfftfreq(len(a), 1 / sr)
    tot = S.sum() + 1e-9
    return float(np.median(f0s)), float((S * f).sum() / tot), float(S[f > 3000].sum() / tot)


def _distance(t, base) -> float:
    return sum(abs(t[i] - base[i]) / max(base[i], 1e-6) for i in range(3))


def _speaker_of(name: str) -> str:
    """`kor_free/2021-12-10/0123/K...wav` → `0123`."""
    parts = Path(name).parts
    return parts[-2] if len(parts) >= 2 else "?"


def main() -> int:
    ap = argparse.ArgumentParser(description="음색으로 원본 화자 찾기")
    ap.add_argument("--tar", help="원천 tar 경로 (풀지 않고 스트리밍으로 읽는다)")
    ap.add_argument("--dir", help="이미 풀어놓은 디렉터리")
    ap.add_argument("--ref", default="voice_profiles/raw/child_6849.wav",
                    help="비교 기준 (원본 화자)")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--limit", type=int, default=0, help="검사할 wav 수 상한 (0=전부)")
    args = ap.parse_args()
    if not args.tar and not args.dir:
        ap.error("--tar 또는 --dir 중 하나가 필요하다")

    ref, sr = sf.read(args.ref)
    if ref.ndim > 1:
        ref = ref.mean(axis=1)
    base = timbre(ref, sr)
    print(f"기준 {args.ref}")
    print(f"  F0 {base[0]:.0f}Hz  중심 {base[1]:.0f}Hz  고역 {base[2]:.3f}\n")

    per = defaultdict(list)
    seen = 0

    def feed(name: str, data: bytes):
        nonlocal seen
        try:
            a, s = sf.read(io.BytesIO(data))
        except Exception:
            return
        if a.ndim > 1:
            a = a.mean(axis=1)
        if len(a) / s < MIN_SEC:
            return
        spk = _speaker_of(name)
        if len(per[spk]) >= MAX_PER_SPEAKER:
            return
        t = timbre(a, s)
        if t:
            per[spk].append(t)
            seen += 1
            if seen % 500 == 0:
                print(f"  …{seen:,}개 분석, 화자 {len(per):,}명")

    if args.tar:
        with tarfile.open(args.tar, "r|") as tf:
            for m in tf:
                if not m.isfile() or not m.name.lower().endswith(".wav"):
                    continue
                if args.limit and seen >= args.limit:
                    break
                f = tf.extractfile(m)
                if f:
                    feed(m.name, f.read())
    else:
        for p in Path(args.dir).rglob("*.wav"):
            if args.limit and seen >= args.limit:
                break
            feed(str(p), p.read_bytes())

    rows = []
    for spk, ts in per.items():
        if len(ts) < 3:
            continue
        med = tuple(float(np.median([t[i] for t in ts])) for i in range(3))
        rows.append((spk, len(ts), med, _distance(med, base)))
    rows.sort(key=lambda r: r[3])

    print(f"\n분석 {seen:,}개 발화 / 화자 {len(per):,}명 (3개 이상 잰 화자 {len(rows):,}명)\n")
    print(f"{'순위':>4}{'화자':>8}{'발화':>6}{'F0':>8}{'중심':>8}{'고역':>8}{'음색차':>9}")
    for i, (spk, n, med, d) in enumerate(rows[:args.top], 1):
        mark = "  ← 매우 유사" if d < 0.15 else ("  ← 유사" if d < 0.30 else "")
        print(f"{i:>4}{spk:>8}{n:>6}{med[0]:>8.0f}{med[1]:>8.0f}{med[2]:>8.3f}{d:>9.3f}{mark}")

    if rows and rows[0][3] < 0.30:
        print(f"\n  가장 가까운 화자: {rows[0][0]} (음색차 {rows[0][3]:.3f})")
        print("  ※ 참고: 원본 91초 안에서도 구간별 음색차가 0.16~0.77 까지 벌어진다.")
        print("     0.15 미만이면 같은 화자일 가능성이 높지만, 귀로 확인할 것.")
    else:
        print("\n  충분히 가까운 화자가 없다 — 다른 tar(Training) 에 있을 수 있다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
