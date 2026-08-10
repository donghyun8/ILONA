"""체크포인트 조합(SoVITS epoch × GPT epoch)별로 같은 문장을 하나씩 뽑는다.

`eval_child_6849_v3.py` 는 음색차·저피크를 **수치로** 재지만, 어느 epoch 이 실제로
좋게 들리는지는 귀로만 판단할 수 있다. 여기서는 조합마다 문장 하나씩만 만든다.

## 조건 고정

seed 를 못 박아 **조합 간 유일한 차이가 가중치**가 되게 한다. 참조는 등록된 것
(`--ref old`, 기본)을 쓴다. 추론 파라미터는 eval 스크립트와 동일하다.

## ⚠ 서버가 떠 있으면 그 가중치를 바꾼다

api_v2 는 프로세스 전역으로 가중치를 하나만 들고 있다. 실행 중에는 서버 응답도
그 조합으로 나온다. 끝나면 `.env` 의 운영 프로필로 되돌린다 — 중간에 죽이면
원복이 안 되므로, 그때는 서버를 재시작할 것.

## 사용

    .venv\\Scripts\\python.exe scripts/make_epoch_samples.py
    .venv\\Scripts\\python.exe scripts/make_epoch_samples.py --ref new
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

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.stdout.reconfigure(encoding="utf-8")

for _line in (REPO / ".env").read_text(encoding="utf-8").splitlines():
    _line = _line.strip()
    if _line and not _line.startswith("#") and "=" in _line:
        _k, _, _v = _line.partition("=")
        os.environ.setdefault(_k.strip(), _v.strip())

BASE = "http://127.0.0.1:9880"
RESULT = REPO / "voice_profiles" / "raw" / "child_6849_v3" / "train_result.json"
REGISTRY = REPO / "voice_profiles" / "registry.json"
OUT = REPO.parent / "epoch_샘플"

INFER = dict(text_lang="ko", prompt_lang="ko", text_split_method="cut5", media_type="wav",
             streaming_mode="false", top_k=15, top_p=1, temperature=1, batch_size=1,
             parallel_infer="true", repetition_penalty=1.35, fragment_interval=0.3)

# 파일명은 ASCII — 전달 도구가 한글 경로에서 깨진다
TEXTS = [("sleep", "아빠 자지마"),
         ("wake", "아빠 일어나"),
         ("question", "아빠, 지금 운전 중에 자기야?")]
SEED = 1234


def set_weights(gpt: str, sovits: str) -> None:
    for ep, w in (("set_gpt_weights", gpt), ("set_sovits_weights", sovits)):
        with urllib.request.urlopen(f"{BASE}/{ep}?" + urllib.parse.urlencode({"weights_path": w}),
                                    timeout=180) as r:
            r.read()


def synth(text: str, ref_a: str, ref_t: str) -> bytes:
    q = dict(INFER); q.update(text=text, ref_audio_path=ref_a, prompt_text=ref_t, seed=SEED)
    with urllib.request.urlopen(f"{BASE}/tts?" + urllib.parse.urlencode(q), timeout=240) as r:
        return r.read()


def measure(d: bytes) -> tuple:
    """길이 / 피크 / 앞무음 / 발화 중간 휴지(120ms 이상) 합계."""
    a, sr = sf.read(io.BytesIO(d))
    if a.ndim > 1:
        a = a.mean(axis=1)
    a = a.astype(np.float32); pk = float(np.abs(a).max()); an = a / (pk or 1)
    w = int(sr * 0.02)
    env = np.convolve(np.abs(an), np.ones(w) / w, mode="same")
    voiced = env > 0.02
    nz = np.where(voiced)[0]
    if not len(nz):
        return len(a) / sr, pk, 0.0, 0.0
    s, e = nz[0], nz[-1]
    inner = voiced[s:e + 1]
    gap, i = 0.0, 0
    while i < len(inner):
        if not inner[i]:
            j = i
            while j < len(inner) and not inner[j]:
                j += 1
            if (j - i) / sr >= 0.12:
                gap += (j - i) / sr
            i = j
        else:
            i += 1
    return len(a) / sr, pk, float(s / sr), gap


def main() -> int:
    ap = argparse.ArgumentParser(description="epoch 조합별 샘플 1개씩")
    ap.add_argument("--ref", choices=["old", "new"], default="old")
    args = ap.parse_args()

    plan = json.loads(RESULT.read_text(encoding="utf-8"))
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    ref = plan["ref_old"] if args.ref == "old" else plan["ref_new"]
    ref_a, ref_t = ref["audio"], ref["text"]

    old = reg["child_6849"]
    combos = [("base", old["gpt_weight"], old["sovits_weight"])]
    for sp in plan["sovits_ckpts"]:
        for gp in plan["gpt_ckpts"]:
            se = Path(sp).stem.split("_e")[-1].split("_")[0]
            ge = Path(gp).stem.split("-e")[-1]
            combos.append((f"S{se}G{ge}", gp, sp))

    OUT.mkdir(parents=True, exist_ok=True)
    for f in OUT.glob("*.wav"):
        f.unlink()
    print(f"참조 {args.ref}  {Path(ref_a).name}  {ref_t!r}")
    print(f"조합 {len(combos)}개 × 문장 {len(TEXTS)}개 = {len(combos)*len(TEXTS)}  seed {SEED}\n")
    print(f"{'조합':10}{'문장':10}{'길이':>7}{'피크':>6}{'앞무음':>8}{'중간휴지':>9}")

    t0 = time.perf_counter()
    for name, gpt, sov in combos:
        set_weights(gpt, sov); time.sleep(1)
        synth(TEXTS[0][1], ref_a, ref_t)                  # 워밍업 — 버린다
        for tag, text in TEXTS:
            d = synth(text, ref_a, ref_t)
            (OUT / f"{name}__{tag}.wav").write_bytes(d)
            dur, pk, lead, gap = measure(d)
            flag = "  ← 무음" if pk < 0.35 else ""
            print(f"  {name:8}{tag:10}{dur:>6.2f}s{pk:>6.2f}{lead:>8.3f}{gap:>8.2f}s{flag}")
        print()

    # 운영 프로필로 원복한다. 이걸 안 하면 서버가 마지막 조합으로 계속 응답한다.
    live = os.environ.get("ILONA_VOICE_PROFILE_ID", "child_6849")
    p = reg[live]
    set_weights(p["gpt_weight"], p["sovits_weight"])
    print(f"가중치 원복: {live}")
    print(f"\n샘플 {len(combos)*len(TEXTS)}개 → {OUT}  ({(time.perf_counter()-t0)/60:.1f}분)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
