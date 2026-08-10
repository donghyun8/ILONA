"""귀로 비교할 샘플을 뽑는다 — 기준 vs v3 후보 조합.

수치(음색차 0.051 vs 0.105)가 실제로 들리는 차이인지는 귀로만 판단할 수 있다.
같은 문장·같은 seed 로 조합별 wav 를 만들어 한 폴더에 모은다.

## 후보

    base        현재 운영 화자 child_6849 (대조군)
    S4G2_old    S4 × G2 + 기존 참조   음색차 0.051  앞무음 0.392s
    S4G2_new    S4 × G2 + v3 참조     음색차 0.071  앞무음 0.097s
    S4G6_old    S4 × G6 + 기존 참조   음색차 0.105  앞무음 0.176s

S4(SoVITS epoch 4)가 두 참조 모두에서 최선이었다. e6(마지막)은 음색차 0.287~0.593 으로
오히려 나빠서 후보에서 뺐다 — 과학습으로 화자 특성이 뭉개진 것으로 보인다.

## 사용

    python scripts/make_samples_v3.py
      → 샘플_v3/  에 조합×문장 wav

TTS 프로세스가 없으면 알아서 띄우고 끝나면 정리한다.
"""

from __future__ import annotations

import io
import json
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

BASE = "http://127.0.0.1:9880"
PROFILE = "child_6849_v3"
RESULT = ROOT / "voice_profiles" / "raw" / PROFILE / "train_result.json"
OUT = Path(r"C:\Users\SSAFY\Downloads\S15P11A403-minjaehyun-voice"
           r"\S15P11A403-minjaehyun-voice\샘플_v3")

INFER = dict(text_lang="ko", prompt_lang="ko", text_split_method="cut5", media_type="wav",
             streaming_mode="false", top_k=15, top_p=1, temperature=1, batch_size=1,
             parallel_infer="true", repetition_penalty=1.35, fragment_interval=0.3)

# 파일명은 ASCII 로 (전달 도구가 한글 경로에서 깨진다)
TEXTS = [("wakeup", "아빠 일어나"),
         ("sleep2", "아빠 자지마."),
         ("sleep3", "아빠 자지말라고!"),
         ("name", "나는 로나야!"),
         ("recover", "깼으면 다행이야, 계속 조심해!"),
         ("question", "아빠 지금 운전 중에 자기야?"),
         ("chat", "응, 딸기가 제일 좋아!")]
SEED = 1234


def tts_alive() -> bool:
    import socket
    s = socket.socket(); s.settimeout(2)
    try:
        s.connect(("127.0.0.1", 9880)); return True
    except Exception:
        return False
    finally:
        s.close()


def ensure_tts() -> bool:
    if tts_alive():
        return False
    print("TTS 기동 중…")
    import os
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
    from server import tts_service
    tts_service.load_model()
    print("  완료\n")
    return True


def set_weights(gpt: str, sovits: str) -> None:
    for ep, w in (("set_gpt_weights", gpt), ("set_sovits_weights", sovits)):
        with urllib.request.urlopen(f"{BASE}/{ep}?" + urllib.parse.urlencode({"weights_path": w}),
                                    timeout=180) as r:
            r.read()


def synth(text: str, ref_a: str, ref_t: str, seed: int) -> bytes:
    q = dict(INFER); q.update(text=text, ref_audio_path=ref_a, prompt_text=ref_t, seed=seed)
    with urllib.request.urlopen(f"{BASE}/tts?" + urllib.parse.urlencode(q), timeout=240) as r:
        return r.read()


def info(d: bytes):
    a, sr = sf.read(io.BytesIO(d))
    if a.ndim > 1:
        a = a.mean(axis=1)
    a = a.astype(np.float32); pk = float(np.abs(a).max()); an = a / (pk or 1)
    nz = np.where(np.abs(an) > 0.01)[0]
    return len(a) / sr, pk, (float(nz[0] / sr) if len(nz) else 0.0)


def main() -> int:
    plan = json.loads(RESULT.read_text(encoding="utf-8"))
    reg = json.loads((ROOT / "voice_profiles" / "registry.json").read_text(encoding="utf-8"))
    old = reg["child_6849"]
    ro, rn = plan["ref_old"], plan["ref_new"]

    def ck(sov_e, gpt_e):
        s = [p for p in plan["sovits_ckpts"] if f"_e{sov_e}_" in Path(p).name][0]
        g = [p for p in plan["gpt_ckpts"] if Path(p).stem.endswith(f"-e{gpt_e}")][0]
        return g, s

    g2, s4 = ck(4, 2)
    g6, _ = ck(4, 6)
    COMBOS = [("base", old["gpt_weight"], old["sovits_weight"], old["ref_audio"], old["ref_text"].strip()),
              ("S4G2_old", g2, s4, ro["audio"], ro["text"]),
              ("S4G2_new", g2, s4, rn["audio"], rn["text"]),
              ("S4G6_old", g6, s4, ro["audio"], ro["text"])]

    started = ensure_tts()
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"{'조합':12}{'문장':12}{'길이':>7}{'피크':>7}{'앞무음':>8}")
    for name, gpt, sov, ra, rt in COMBOS:
        set_weights(gpt, sov); time.sleep(1)
        synth(TEXTS[0][1], ra, rt, SEED)          # 워밍업
        for tag, text in TEXTS:
            d = synth(text, ra, rt, SEED)
            (OUT / f"{name}__{tag}.wav").write_bytes(d)
            dur, pk, lead = info(d)
            flag = "  ← 무음" if pk < 0.35 else ""
            print(f"  {name:10}{tag:12}{dur:>6.2f}s{pk:>7.2f}{lead:>8.3f}{flag}")
        print()

    set_weights(old["gpt_weight"], old["sovits_weight"])
    if started:
        from server import tts_service
        tts_service.shutdown()
    print(f"샘플 {len(COMBOS)*len(TEXTS)}개 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
