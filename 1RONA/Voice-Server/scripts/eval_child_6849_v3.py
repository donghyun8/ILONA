"""`child_6849_v3` 체크포인트 조합 비교 — 조건 완전 고정.

## 왜 조합을 비교하나

52분 데이터에서는 **마지막 epoch 이 화자 재현에 가장 좋다는 보장이 없다.**
과학습으로 화자 특성이 뭉개질 수도, 덜 학습돼 base prior 가 남을 수도 있다.
SoVITS e2/e4/e6 × GPT e2~e10 을 각각 물려서 실제로 재본다.

증상별로 어느 쪽이 원인인지도 갈린다 — v2 실험에서 이미 확인했다.

    자연스러움 변화 ↔ GPT   (고역비를 올렸다)
    음높이 변화     ↔ SoVITS (F0 를 올렸다)

## 고정하는 것 — 이게 없으면 비교가 무의미하다

    참조 오디오      동일 (기본은 기존 child_6849 것, --ref new 로 전환)
    참조 텍스트      정확한 값 (v2 때는 옛 오타본을 써서 실험이 통째로 무효였다)
    테스트 문장      동일
    seed             동일 (기본 3개)
    추론 파라미터     top_k / top_p / temperature / batch_size /
                     parallel_infer / repetition_penalty / fragment_interval / streaming_mode

**가중치 전환 시간은 측정에 넣지 않는다.** 조합마다 전환 후 워밍업 1회를 버리고 잰다.

## 지표

    저피크율   피크 < 0.35 인 생성 비율. v2 의 핵심 증상이었다.
    음색차     기준(child_6849 + 기존 참조) 대비 F0·스펙트럼중심·고역비 상대오차 합
    앞무음     TTS 시작 지연에 직결
    합성ms     참고용 (전환 시간 제외)

## 사용

    python scripts/eval_child_6849_v3.py                 # 기존 참조로 비교
    python scripts/eval_child_6849_v3.py --ref new       # v3 자체 참조로 비교
    python scripts/eval_child_6849_v3.py --seeds 1234    # 빠르게

TTS 프로세스(api_v2, 9880)가 떠 있어야 한다. 서버 전체는 필요 없다.
"""

from __future__ import annotations

import argparse
import io
import json
import statistics as st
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
REGISTRY = ROOT / "voice_profiles" / "registry.json"

# 추론 파라미터 — 조합 간 유일한 차이가 가중치가 되도록 전부 못 박는다
INFER = dict(text_lang="ko", prompt_lang="ko", text_split_method="cut5", media_type="wav",
             streaming_mode="false", top_k=15, top_p=1, temperature=1, batch_size=1,
             parallel_infer="true", repetition_penalty=1.35, fragment_interval=0.3)

TEXTS = ["나는 로나야!", "아빠 자지마.", "깼으면 다행이야, 계속 조심해!"]


def tts_alive() -> bool:
    try:
        with urllib.request.urlopen(f"{BASE}/control?command=ping", timeout=3):
            return True
    except Exception:
        # /control 이 없거나 다른 응답이어도 연결만 되면 살아 있는 것으로 본다
        import socket
        s = socket.socket()
        s.settimeout(2)
        try:
            s.connect(("127.0.0.1", 9880))
            return True
        except Exception:
            return False
        finally:
            s.close()


def ensure_tts() -> bool:
    """TTS 프로세스(api_v2, 9880)가 없으면 띄운다.

    이 평가는 **서버 전체가 아니라 TTS 만** 있으면 된다. 학습 때 서버를 내리면서
    TTS 도 같이 죽기 때문에, 여기서 알아서 올린다 (STT/LLM 은 안 띄운다 — VRAM 절약).
    """
    if tts_alive():
        return False
    print("TTS 프로세스가 없어 기동합니다 (STT/LLM 은 띄우지 않음)…")
    import os
    from pathlib import Path as _P
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
    from server import tts_service
    tts_service.load_model()
    print("  TTS 기동 완료\n")
    return True


def set_weights(gpt: str, sovits: str) -> None:
    for ep, w in (("set_gpt_weights", gpt), ("set_sovits_weights", sovits)):
        with urllib.request.urlopen(f"{BASE}/{ep}?" + urllib.parse.urlencode({"weights_path": w}),
                                    timeout=180) as r:
            r.read()


def synth(text: str, ref_audio: str, ref_text: str, seed: int):
    q = dict(INFER); q.update(text=text, ref_audio_path=ref_audio, prompt_text=ref_text, seed=seed)
    t0 = time.perf_counter()
    with urllib.request.urlopen(f"{BASE}/tts?" + urllib.parse.urlencode(q), timeout=240) as r:
        d = r.read()
    return d, (time.perf_counter() - t0) * 1000


def feat(d: bytes) -> dict:
    a, sr = sf.read(io.BytesIO(d))
    if a.ndim > 1:
        a = a.mean(axis=1)
    a = a.astype(np.float32)
    pk = float(np.abs(a).max())
    an = a / (pk or 1)
    nz = np.where(np.abs(an) > 0.01)[0]
    lead = float(nz[0] / sr) if len(nz) else 0.0
    x = an[np.abs(an) > 0.02]
    f0s = []
    hop, w = int(sr * 0.03), int(sr * 0.06)
    for i in range(0, max(0, len(x) - w), hop):
        s = x[i:i + w] * np.hanning(w)
        c = np.correlate(s, s, mode="full")[w - 1:]
        lo, hi = int(sr / 500), int(sr / 80)
        if hi >= len(c):
            continue
        k = int(np.argmax(c[lo:hi])) + lo
        if c[k] > 0.3 * c[0]:
            f0s.append(sr / k)
    S = np.abs(np.fft.rfft(x * np.hanning(len(x)))) if len(x) > 100 else np.array([1.0])
    f = np.fft.rfftfreq(len(x), 1 / sr) if len(x) > 100 else np.array([0.0])
    tot = S.sum() + 1e-9
    return dict(dur=len(a) / sr, pk=pk, lead=lead,
                f0=float(np.median(f0s)) if f0s else 0.0,
                cen=float((S * f).sum() / tot), hi=float(S[f > 3000].sum() / tot))


def run(gpt: str, sovits: str, ref_a: str, ref_t: str, seeds) -> list:
    set_weights(gpt, sovits)
    time.sleep(1)
    synth(TEXTS[0], ref_a, ref_t, seeds[0])          # 워밍업 — 측정에서 제외
    out = []
    for t in TEXTS:
        for s in seeds:
            d, ms = synth(t, ref_a, ref_t, s)
            x = feat(d); x["ms"] = ms
            out.append(x)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="체크포인트 조합 비교")
    ap.add_argument("--ref", choices=["old", "new"], default="old",
                    help="old=기존 child_6849 참조(음색 비교 기준) / new=v3 자체 참조")
    ap.add_argument("--seeds", type=int, nargs="+", default=[1234, 777, 20260809])
    args = ap.parse_args()

    if not RESULT.exists():
        print(f"학습 결과가 없습니다: {RESULT}")
        print("먼저 scripts/train_child_6849_v3.py 를 실행하세요.")
        return 1
    plan = json.loads(RESULT.read_text(encoding="utf-8"))
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))

    ref = plan["ref_old"] if args.ref == "old" else plan["ref_new"]
    ref_a, ref_t = ref["audio"], ref["text"]
    print(f"참조: {args.ref}  {Path(ref_a).name}")
    print(f"  텍스트 {ref_t!r}")
    print(f"seed {args.seeds} · 문장 {len(TEXTS)}개 · 추론 파라미터 고정\n")

    started_here = ensure_tts()

    # 기준선 = 현재 운영 화자, 같은 참조·같은 조건
    old = reg["child_6849"]
    B = run(old["gpt_weight"], old["sovits_weight"], ref_a, ref_t, args.seeds)
    med = lambda R, k: st.median([r[k] for r in R])
    base = (med(B, "f0"), med(B, "cen"), med(B, "hi"))
    print(f"{'조합':26}{'저피크':>8}{'피크':>7}{'앞무음':>8}{'길이':>7}{'F0':>6}{'음색차':>8}{'합성ms':>8}")
    lowb = sum(1 for r in B if r["pk"] < 0.35)
    print(f"  {'[기준] child_6849':24}{lowb:>3}/{len(B)}{med(B,'pk'):>7.2f}{med(B,'lead'):>8.3f}"
          f"{med(B,'dur'):>6.2f}s{base[0]:>6.0f}{0.0:>8.3f}{med(B,'ms'):>8.0f}")

    rows = []
    for sp in plan["sovits_ckpts"]:
        for gp in plan["gpt_ckpts"]:
            se = Path(sp).stem.split("_e")[-1].split("_")[0]
            ge = Path(gp).stem.split("-e")[-1]
            name = f"S{se} × G{ge}"
            R = run(gp, sp, ref_a, ref_t, args.seeds)
            cur = (med(R, "f0"), med(R, "cen"), med(R, "hi"))
            dist = sum(abs(a - b) / max(b, 1e-6) for a, b in zip(cur, base))
            low = sum(1 for r in R if r["pk"] < 0.35)
            rows.append((name, low, len(R), med(R, "pk"), med(R, "lead"), med(R, "dur"),
                         cur[0], dist, med(R, "ms"), sp, gp))
            print(f"  {name:24}{low:>3}/{len(R)}{med(R,'pk'):>7.2f}{med(R,'lead'):>8.3f}"
                  f"{med(R,'dur'):>6.2f}s{cur[0]:>6.0f}{dist:>8.3f}{med(R,'ms'):>8.0f}")

    print("\n" + "=" * 70)
    ok = [r for r in rows if r[1] == 0]
    print(f"저피크 0 인 조합 {len(ok)}/{len(rows)}")
    if ok:
        ok.sort(key=lambda r: r[7])
        print("\n음색이 기준과 가까운 순 (저피크 0 인 것만):")
        for r in ok[:5]:
            print(f"  {r[0]:14} 음색차 {r[7]:.3f}  앞무음 {r[4]:.3f}s  합성 {r[8]:.0f}ms")
        b = ok[0]
        print(f"\n추천: {b[0]}  (음색차 {b[7]:.3f})")
        print(f"  --sovits \"{b[9]}\"")
        print(f"  --gpt    \"{b[10]}\"")
    else:
        print("★ 모든 조합에서 저피크가 발생했습니다 — 데이터/학습을 다시 봐야 합니다.")

    out = ROOT / "voice_profiles" / "raw" / PROFILE / f"eval_{args.ref}.json"
    out.write_text(json.dumps([{
        "combo": r[0], "low_peak": r[1], "n": r[2], "peak": r[3], "lead": r[4],
        "dur": r[5], "f0": r[6], "timbre_dist": r[7], "ms": r[8],
        "sovits": r[9], "gpt": r[10]} for r in rows], ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n기록: {out}")

    set_weights(old["gpt_weight"], old["sovits_weight"])
    print("TTS 가중치 원복: child_6849")
    if started_here:
        # 이 스크립트가 띄운 TTS 는 여기서 정리한다. 서버를 다시 올릴 때
        # 9880 을 물고 있는 고아 프로세스가 남으면 기동이 실패한다.
        from server import tts_service
        tts_service.shutdown()
        print("이 스크립트가 띄운 TTS 프로세스 종료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
