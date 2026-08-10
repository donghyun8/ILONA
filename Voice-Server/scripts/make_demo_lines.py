"""시연 대본 고정 대사를 엣지 재생용으로 뽑는다.

## 목적

Orin 이 파일로 재생할 대사라 **LLM 도 지연도 상관없다.** 오직 음질만 본다.
그래서 운영 화자(안정성 우선)가 아니라 **음색이 가장 가까운 조합**을 쓴다.

    운영     child_6849          무음 0%      음색 기준선
    여기     child_6849_v3_old   무음 17%     음색차 0.051 (15개 조합 중 1위)

무음이 나와도 상관없다 — 후보를 여러 개 뽑아서 실패분을 버리고 좋은 것만 남긴다.

## 뽑는 방식

문구마다 TAKES 회 합성해서, 아래를 통과한 것 중 **끝 끊김이 적은 순으로 KEEP 개**를 남긴다.

    피크 >= 0.35          거의 무음이면 버린다
    끝클릭 = |마지막 샘플|  0 으로 안 내려가고 잘리면 딸깍 소리가 난다

후처리(postprocess_for_tts)는 **쓰지 않는다.** 서버는 문말 느낌표를 마침표로
바꾸기도 하는데, 깨우는 대사는 느낌표의 끝음 상승(+224Hz/s)이 필요하다.

## ⚠ 서버 가중치를 잠깐 바꾼다

api_v2 는 가중치를 프로세스 전역으로 하나만 들고 있다. 끝나면 .env 의 운영
프로필로 되돌린다. 중간에 죽이면 원복이 안 되니 그때는 서버를 재시작할 것.

## 사용

    python scripts/make_demo_lines.py
    python scripts/make_demo_lines.py --profile child_6849 --takes 10
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

for _l in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    _l = _l.strip()
    if _l and not _l.startswith("#") and "=" in _l:
        _k, _, _v = _l.partition("=")
        os.environ.setdefault(_k.strip(), _v.strip())

BASE = "http://127.0.0.1:9880"
OUT = ROOT.parent / "시연_대사"
REGISTRY = ROOT / "voice_profiles" / "registry.json"

INFER = dict(text_lang="ko", prompt_lang="ko", text_split_method="cut5", media_type="wav",
             streaming_mode="false", top_k=15, top_p=1, temperature=1, batch_size=1,
             parallel_infer="true", repetition_penalty=1.35, fragment_interval=0.3)

# (파일명, 문구, 비고). 파일명은 ASCII — 엣지로 넘길 때 한글 경로가 깨진다.
LINES = [
    ("s1_greeting", "조심히 운전해 아빠!", ""),
    ("s2_wake1", "아빠 일어나!", "마침표→느낌표 (깨우는 톤)"),
    # ⚠ 의미가 갈리는 대사 — 양쪽 다 뽑아서 귀로 고른다
    ("s2_ack_A_bwajwo", "깼으니 다행이야. 계속 잘 봐줘!", "A: 아빠가 앞을 봐라"),
    ("s2_ack_B_bwajulge", "깼으니 다행이야. 계속 잘 봐줄게!", "B: 로나가 지켜본다"),
    ("s3_wake2", "아빠 자지마!", ""),
    ("s3_wake3", "아빠 자지말라고!", ""),
    ("s3_reststop", "몇 분 거리에 졸음쉼터 있어. 쉬었다가 가자!", "가→가자 (명령→권유)"),
    ("s3_chat", "아빠 조는거 아니지? 가는 동안 얘기할까?", ""),
    ("s3_joke_q", "세상에서 가장 뜨거운 과일은?", ""),
    # ⚠ 웃음 표기도 갈린다. 'ㅋㅋㅋㅋ' 는 TTS 가 못 읽는다
    ("s3_joke_a_A_hahaha", "정답! 하하하!", "A: 느낌표로 끊음"),
    ("s3_joke_a_B_jeongdabiya", "정답이야 하하하!", "B: 한 조각 — 짧은 조각 붕괴를 피한다"),
    ("s3_joke_a_C_hihi", "정답! 아빠 똑똑하다!", "C: 웃음 대신 칭찬"),
    ("s4_yaho", "야호! 출발!", "대본에 없던 +α — 넣을지 자체를 판단"),
    ("s4_yaho_long", "야호! 아빠 출발하자!", "+α 변형 (짧은 조각 붕괴 회피)"),
]


def set_weights(gpt: str, sovits: str) -> None:
    for ep, w in (("set_gpt_weights", gpt), ("set_sovits_weights", sovits)):
        with urllib.request.urlopen(f"{BASE}/{ep}?" + urllib.parse.urlencode({"weights_path": w}),
                                    timeout=180) as r:
            r.read()


def synth(text: str, ref_a: str, ref_t: str) -> bytes:
    q = dict(INFER)
    q.update(text=text, ref_audio_path=ref_a, prompt_text=ref_t)
    with urllib.request.urlopen(f"{BASE}/tts?" + urllib.parse.urlencode(q), timeout=240) as r:
        return r.read()


def measure(d: bytes) -> dict:
    a, sr = sf.read(io.BytesIO(d))
    if a.ndim > 1:
        a = a.mean(axis=1)
    a = a.astype(np.float32)
    pk = float(np.abs(a).max())
    if pk <= 0:
        return dict(ok=False, peak=0.0, dur=0.0, click=1.0, lead=0.0)
    an = a / pk
    nz = np.where(np.abs(an) > 0.01)[0]
    return dict(ok=pk >= 0.35, peak=pk, dur=len(a) / sr,
                click=float(abs(a[-1]) / pk),
                lead=float(nz[0] / sr) if len(nz) else 0.0)


def main() -> int:
    ap = argparse.ArgumentParser(description="시연 고정 대사 생성")
    ap.add_argument("--profile", default="child_6849_v3_old")
    ap.add_argument("--takes", type=int, default=8, help="문구당 합성 횟수")
    ap.add_argument("--keep", type=int, default=5, help="남길 개수")
    args = ap.parse_args()

    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    if args.profile not in reg:
        print(f"프로필이 없습니다: {args.profile}  (있는 것: {sorted(reg)})")
        return 1
    p = reg[args.profile]
    live_id = os.environ.get("ILONA_VOICE_PROFILE_ID", "child_6849")

    OUT.mkdir(parents=True, exist_ok=True)
    for f in OUT.glob("*.wav"):
        f.unlink()

    print(f"화자 {args.profile}  (운영 중인 것은 {live_id})")
    print(f"참조 {Path(p['ref_audio']).name}  {p['ref_text'].strip()!r}")
    print(f"문구 {len(LINES)}개 × {args.takes}회 합성 → 좋은 것 {args.keep}개씩\n")

    set_weights(p["gpt_weight"], p["sovits_weight"])
    time.sleep(1)
    synth(LINES[0][1], p["ref_audio"], p["ref_text"].strip())      # 워밍업

    t0 = time.perf_counter()
    print(f"{'파일명':26}{'버림':>6}{'길이':>7}{'피크':>6}{'끝클릭':>7}{'앞무음':>8}  문구")
    total = 0
    for name, text, note in LINES:
        cands = []
        for _ in range(args.takes):
            d = synth(text, p["ref_audio"], p["ref_text"].strip())
            m = measure(d)
            if m["ok"]:
                cands.append((m, d))
        dropped = args.takes - len(cands)
        cands.sort(key=lambda c: c[0]["click"])          # 끊김 적은 순
        keep = cands[: args.keep]
        for i, (m, d) in enumerate(keep, 1):
            (OUT / f"{name}_{i}.wav").write_bytes(d)
        total += len(keep)
        if keep:
            m = keep[0][0]
            print(f"  {name:24}{dropped:>4}/{args.takes}{m['dur']:>6.2f}s{m['peak']:>6.2f}"
                  f"{m['click']:>7.3f}{m['lead']:>8.3f}  {text}")
        else:
            print(f"  {name:24}{dropped:>4}/{args.takes}  ✗ 전부 실패  {text}")
        if note:
            print(f"    └ {note}")

    live = reg[live_id]
    set_weights(live["gpt_weight"], live["sovits_weight"])
    print(f"\n가중치 원복: {live_id}")
    print(f"파일 {total}개 → {OUT}   ({(time.perf_counter()-t0)/60:.1f}분)")
    print("\n엣지로 넘길 때 raw PCM 이 필요하면:")
    print("  ffmpeg -i s1_greeting_1.wav -f s16le -ar 32000 -ac 1 s1_greeting.pcm")
    return 0


if __name__ == "__main__":
    sys.exit(main())
