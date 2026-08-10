"""학습 데이터의 응답을 **실제로 합성해** 무음이 나는 문장을 찾아낸다.

## 왜 필요한가

2026-08-09 실측에서 GPT-SoVITS 는 **10자 미만 입력에서 17% 가 무음**이 된다.
학습 데이터가 짧은 응답을 가르치면 모델이 짧게 답하고, 그게 그대로 무음·재시도·
지연으로 나온다. 그래서 학습 **전에** 데이터 쪽에서 걸러야 한다.

길이 규칙(10자 이상)은 make_v6_data.py 가 이미 막지만, 길이만으로 안 잡히는
문장이 있다 — 실측에서 '아빠 기다리는 중이었어!'(12자)가 피크 0.017 로 붕괴했다.
그래서 규칙이 아니라 **합성해서** 확인한다.

## 방법

1차로 전 문장을 1회씩 돌린다. 실패한 것만 REPEAT 회 더 돌려서 **우연과 상습을
구분한다** — 기본 실패율이 있으므로 1회 실패는 근거가 못 된다.

## 사용

    # 서버(또는 api_v2 9880)가 떠 있어야 한다
    python bench/check_tts_safety.py                      # 신규 v6 만
    python bench/check_tts_safety.py --file bench/answers_v6_combined.jsonl
    python bench/check_tts_safety.py --repeat 5
"""

from __future__ import annotations

import argparse
import json
import os
import statistics as st
import sys
import time
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

for _l in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    _l = _l.strip()
    if _l and not _l.startswith("#") and "=" in _l:
        _k, _, _v = _l.partition("=")
        os.environ.setdefault(_k.strip(), _v.strip())

BASE = "http://127.0.0.1:9880"
MIN_PEAK = 0.35


def synth_peak(text: str, prof: dict) -> tuple:
    """(첫 청크 피크, 전체 피크). 서버와 같은 파라미터로 부른다."""
    q = dict(text=text, text_lang="ko", ref_audio_path=prof["ref_audio"],
             prompt_text=prof["ref_text"], prompt_lang="ko", text_split_method="cut5",
             media_type="raw", streaming_mode="true", min_chunk_length=16,
             overlap_length=2, speed_factor=1.0, temperature=1.0)
    cs = []
    with requests.get(f"{BASE}/tts", params=q, stream=True, timeout=180) as r:
        r.raise_for_status()
        for c in r.iter_content(chunk_size=None):
            if c:
                cs.append(c)

    def pk(b):
        return (float(np.abs(np.frombuffer(b[: len(b) // 2 * 2], dtype=np.int16)).max()) / 32768.0
                if len(b) >= 2 else 0.0)

    return pk(cs[0] if cs else b""), pk(b"".join(cs))


def main() -> int:
    ap = argparse.ArgumentParser(description="학습 데이터 응답의 TTS 안정성 검사")
    ap.add_argument("--file", default="bench/answers_v6.jsonl")
    ap.add_argument("--repeat", type=int, default=4, help="1차 실패분 재검 횟수")
    args = ap.parse_args()

    reg = json.loads((ROOT / "voice_profiles" / "registry.json").read_text(encoding="utf-8"))
    pid = os.environ.get("ILONA_VOICE_PROFILE_ID", "child_6849")
    prof = reg[pid]

    rows = [json.loads(l) for l in Path(args.file).read_text(encoding="utf-8").splitlines() if l.strip()]
    items = [(r["id"], a) for r in rows for a in r["answers"]]
    print(f"화자 {pid} · 문장 {len(items)}개 · 1차 1회 → 실패분만 {args.repeat}회 재검\n")

    t0 = time.perf_counter()
    fails = []
    for i, (rid, a) in enumerate(items, 1):
        f, w = synth_peak(a, prof)
        if f < MIN_PEAK or w < MIN_PEAK:
            fails.append((rid, a))
        if i % 40 == 0:
            print(f"  {i}/{len(items)}  1차 실패 {len(fails)}개  ({(time.perf_counter()-t0)/60:.1f}분)")

    print(f"\n1차: {len(fails)}/{len(items)} 실패 ({len(fails)/len(items)*100:.0f}%)")
    if not fails:
        print("전부 통과 — 고칠 문장이 없습니다.")
        return 0

    print(f"\n재검 {args.repeat}회:")
    print(f"  {'id':12}{'실패':>7}{'피크중앙':>10}{'길이':>6}  문장")
    chronic = []
    for rid, a in fails:
        pks = []
        for _ in range(args.repeat):
            f, w = synth_peak(a, prof)
            pks.append(min(f, w))
        bad = sum(1 for x in pks if x < MIN_PEAK)
        mark = ""
        if bad >= max(2, args.repeat // 2):
            chronic.append((rid, a, bad))
            mark = "  ← 상습, 고칠 것"
        print(f"  {rid:12}{bad:>4}/{args.repeat}{st.median(pks):>10.2f}{len(a):>6}  {a}{mark}")

    print(f"\n{'='*72}")
    print(f"우연 실패 {len(fails)-len(chronic)}개 / **상습 실패 {len(chronic)}개**")
    if chronic:
        print("\n아래 문장을 make_v6_data.py 에서 고치세요:")
        for rid, a, bad in chronic:
            print(f"  {rid:12} {bad}/{args.repeat}  {a}")
    print(f"\n소요 {(time.perf_counter()-t0)/60:.1f}분")
    return 0


if __name__ == "__main__":
    sys.exit(main())
