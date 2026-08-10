"""ElevenLabs로 참조 오디오 후보를 만들고, GPT-SoVITS에 꽂아 A/B 비교한다.

배경: 현재 운영 화자 child_6849 의 원본이 16kHz 라 출력 대역이 8kHz 에서 잘린다.
2026-08-06 실측으로 "출력 대역은 학습 데이터가 아니라 **참조 오디오**가 결정한다"를
확인했다 (child 가중치 고정 + minjae 참조로 바꾸니 8kHz 가 -56.2 → -40.1dB).
따라서 고대역 참조를 넣으면 재학습 없이 음질이 올라간다. 단 **음색도 그 화자가 된다**
(F0 405 → 92.5Hz). 이 스크립트는 그 교체 후보를 만들고 정량 비교하는 도구다.

사용 ① 파일에서 (권장) — ElevenLabs 웹 UI 에서 받은 mp3/wav 를 그대로 넣는다.
    python scripts/make_reference_from_elevenlabs.py --ref-file "다운로드\voice.mp3" --synth
    python scripts/make_reference_from_elevenlabs.py --ref-file a.mp3 b.mp3 c.mp3 --synth

    **무료 티어는 API 로 프리메이드(성인) 음성만 쓸 수 있다.** Voice Library 와
    Voice Design 은 API 접근이 막혀 있으므로, 여자 아이 목소리는 웹 UI 에서 만들어
    파일로 받아 이 경로로 넣는다. mp3 여도 된다 — 44.1kHz mp3 는 15~16kHz 까지
    살아있어서 현재 천장(8kHz)보다 한참 위다. 내부에서 48kHz wav 로 변환한다.

사용 ② API 로 (유료 티어에서 라이브러리 음성을 쓸 때)
    set ELEVENLABS_API_KEY=...
    python scripts/make_reference_from_elevenlabs.py --list-voices
    python scripts/make_reference_from_elevenlabs.py --voice-id <ID> --synth

--synth 는 서버(=GPT-SoVITS api_v2, 9880)가 떠 있어야 한다.
생성물은 ref_candidates/ 에 남는다. 기존 프로필은 건드리지 않는다.

판정 기준
    F0  현재 child 참조가 415Hz 다. **참조가 음색을 지배**하므로 300Hz 이상이어야
        아이 캐릭터가 유지된다. 200Hz 대면 성인 여성 목소리가 된다.
    대역 8k/10k 가 현재(-56.9 / -98.9dB)보다 높으면 음질 개선이다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import requests
import soundfile as sf

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT.parent / "ref_candidates"
API = "https://api.elevenlabs.io/v1"
SOVITS = "http://127.0.0.1:9880"

# 참조 대본. 10초 안팎이 적당하고, **원하는 어조 그대로** 읽히므로 실제 서비스 문장에
# 가깝게 쓴다. 우리가 대본을 정하므로 prompt_text 가 100% 정확하다 —
# 지금 child_6849 의 ref_text 는 ASR 오인식이 섞여 있다
# (" 부모님 사랑합니다 새로운 유치원을 가는 날이 없다").
REF_TEXT = "아빠 많이 졸려 보여, 잠깐 쉬었다 가자. 조금만 더 가면 휴게소야, 거기서 쉬면 돼."

# 어조 프리셋. stability 를 낮추면 감정 폭이 커지고, style 을 올리면 톤이 뚜렷해진다.
# 참조 오디오는 "표현이 살아있되 안정적"인 쪽이 합성이 덜 흔들린다.
PRESETS = {
    "차분": dict(stability=0.70, similarity_boost=0.75, style=0.00),
    "기본": dict(stability=0.50, similarity_boost=0.75, style=0.15),
    "다정": dict(stability=0.40, similarity_boost=0.80, style=0.35),
    "재촉": dict(stability=0.30, similarity_boost=0.75, style=0.50),
}


def _key() -> str:
    k = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not k:
        sys.exit("ELEVENLABS_API_KEY 환경변수가 없다.")
    return k


def list_voices() -> None:
    r = requests.get(f"{API}/voices", headers={"xi-api-key": _key()}, timeout=30)
    r.raise_for_status()
    rows = r.json().get("voices", [])
    print(f"{'voice_id':24} {'이름':18} {'성별':6} {'언어/설명'}")
    print("-" * 96)
    for v in rows:
        lab = v.get("labels") or {}
        desc = " ".join(str(lab.get(k, "")) for k in ("language", "accent", "age", "use_case"))
        print(f"{v.get('voice_id',''):24} {str(v.get('name',''))[:17]:18} "
              f"{str(lab.get('gender',''))[:5]:6} {desc.strip()}")
    print("\n한국어 여성 음성을 고른 뒤 --voice-id 로 넘긴다. "
          "(라이브러리에 없으면 elevenlabs.io 에서 Voice Library 검색)")


def generate(voice_id: str, fmt: str) -> list[Path]:
    """프리셋별로 참조 후보를 뽑는다. 실패 포맷은 mp3 로 자동 폴백한다."""
    OUT_DIR.mkdir(exist_ok=True)
    made = []
    for name, vs in PRESETS.items():
        body = {
            "text": REF_TEXT,
            "model_id": "eleven_multilingual_v2",
            "language_code": "ko",
            "voice_settings": {**vs, "use_speaker_boost": True, "speed": 1.0},
            "seed": 42,                       # 재현 가능하게 고정
        }
        use_fmt = fmt
        for attempt in range(2):
            r = requests.post(f"{API}/text-to-speech/{voice_id}",
                              params={"output_format": use_fmt},
                              headers={"xi-api-key": _key(), "Content-Type": "application/json"},
                              json=body, timeout=120)
            if r.status_code == 200:
                break
            if attempt == 0 and use_fmt != "mp3_44100_128":
                print(f"  [{name}] {use_fmt} 실패({r.status_code}) → mp3_44100_128 로 재시도")
                use_fmt = "mp3_44100_128"
                continue
            sys.exit(f"[{name}] 생성 실패 {r.status_code}: {r.text[:300]}")

        ext = "wav" if use_fmt.startswith(("wav", "pcm")) else "mp3"
        p = OUT_DIR / f"ref_{name}.{ext}"
        p.write_bytes(r.content)
        # GPT-SoVITS 는 wav 를 받는다. mp3 면 변환한다 (대역은 mp3 가 이미 갖고 있다).
        if ext == "mp3":
            import subprocess
            wav = p.with_suffix(".wav")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(p),
                            "-ar", "48000", "-ac", "1", str(wav)], check=True)
            p = wav
        made.append(p)
        print(f"  [{name}] {p.name}  {p.stat().st_size/1024:.0f}KB  ({use_fmt})")
    return made


def measure(path: Path, label: str) -> dict:
    """F0(음색)와 고역 에너지(대역)를 잰다. 기존 분석과 같은 방식이다."""
    x, sr = sf.read(str(path), dtype="float32")
    if x.ndim > 1:
        x = x.mean(1)

    vals, n = [], int(sr * 0.04)
    for i in range(0, len(x) - n, n):
        s = x[i:i + n]
        if np.sqrt((s ** 2).mean()) < 0.02:
            continue
        s = s - s.mean()
        c = np.correlate(s, s, "full")[n - 1:]
        lo, hi = int(sr / 500), int(sr / 70)
        if hi >= len(c):
            continue
        k = lo + int(np.argmax(c[lo:hi]))
        if c[k] > 0.3 * c[0]:
            vals.append(sr / k)
    f0 = float(np.median(vals)) if vals else 0.0

    N = 8192
    win, S, cnt = np.hanning(N), np.zeros(N // 2 + 1), 0
    for i in range(0, len(x) - N, N // 2):
        s = x[i:i + N]
        if np.sqrt((s ** 2).mean()) < 1e-3:
            continue
        S += np.abs(np.fft.rfft(s * win)) ** 2
        cnt += 1
    S /= max(cnt, 1)
    f = np.fft.rfftfreq(N, 1 / sr)
    pk = S[(f > 200) & (f < 1000)].max()

    def dB(hz):
        return 10 * np.log10(max(S[np.argmin(abs(f - hz))], 1e-20) / pk) if hz < sr / 2 else None

    out = dict(label=label, sr=sr, dur=len(x) / sr, f0=f0,
               b6=dB(6000), b8=dB(8000), b10=dB(10000), b12=dB(12000))
    fmt = lambda v: f"{v:6.1f}" if v is not None else "     ·"
    print(f"{label:22} SR {sr:>5}  {out['dur']:4.1f}s  F0 {f0:6.1f}Hz   "
          f"6k {fmt(out['b6'])}  8k {fmt(out['b8'])}  10k {fmt(out['b10'])}  12k {fmt(out['b12'])}")
    return out


def synth_with(ref: Path, text: str, tag: str) -> dict:
    """child_6849 가중치를 유지한 채 참조만 바꿔 합성한다 (가중치는 서버가 이미 로드한 것)."""
    params = {"text": text, "text_lang": "ko", "ref_audio_path": str(ref),
              "prompt_text": REF_TEXT, "prompt_lang": "ko",
              "text_split_method": "cut5", "media_type": "raw", "streaming_mode": "true"}
    t0, first, buf = time.perf_counter(), None, b""
    with requests.get(f"{SOVITS}/tts", params=params, stream=True, timeout=180) as r:
        r.raise_for_status()
        for c in r.iter_content(chunk_size=None):
            if not c:
                continue
            if first is None:
                first = (time.perf_counter() - t0) * 1000
            buf += c
    pcm = np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768
    out = OUT_DIR / f"synth_{tag}.wav"
    sf.write(str(out), pcm, 32000, subtype="PCM_16")
    res = measure(out, f"→ 합성 {tag}")
    res["first_chunk_ms"] = first
    print(f"{'':22} 첫 청크 {first:.0f}ms")
    return res


def adopt(paths: list[str]) -> list[Path]:
    """웹 UI 에서 받은 파일을 참조 후보로 들인다. mp3 등은 48kHz mono wav 로 변환한다."""
    import subprocess
    OUT_DIR.mkdir(exist_ok=True)
    made = []
    for src in paths:
        p = Path(src).expanduser()
        if not p.exists():
            sys.exit(f"파일이 없다: {p}")
        dst = OUT_DIR / f"ref_{p.stem}.wav"
        # 원본 SR 이 48k 를 넘어도 48k 로 맞춘다 (GPT-SoVITS 가 32k 로 다시 내리므로
        # 48k 면 충분하고, 여기서 중요한 건 8kHz 위가 살아있느냐다).
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(p),
                        "-ar", "48000", "-ac", "1", str(dst)], check=True)
        print(f"  {p.name} → {dst.name}")
        made.append(dst)
    return made


def main() -> None:
    global REF_TEXT
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-voices", action="store_true")
    ap.add_argument("--voice-id")
    ap.add_argument("--ref-file", nargs="+", metavar="PATH",
                    help="ElevenLabs 웹 UI 등에서 받은 오디오 파일(mp3/wav). 여러 개 가능")
    ap.add_argument("--ref-text", default=REF_TEXT,
                    help="참조 오디오의 **정확한** 대본. GPT-SoVITS 정렬에 쓰인다")
    ap.add_argument("--format", default="wav_48000",
                    help="wav_48000(무료 가능) / pcm_48000 / mp3_44100_128. 실패 시 mp3 자동 폴백")
    ap.add_argument("--synth", action="store_true", help="GPT-SoVITS 로 실제 합성해 A/B (서버 필요)")
    args = ap.parse_args()
    REF_TEXT = args.ref_text

    if args.list_voices:
        list_voices()
        return

    if args.ref_file:
        print(f"\n[1/3] 파일 {len(args.ref_file)}개를 참조 후보로 변환 (48kHz mono wav)")
        refs = adopt(args.ref_file)
    elif args.voice_id:
        print(f"\n[1/3] 참조 후보 생성 (프리셋 {len(PRESETS)}개, {args.format})")
        refs = generate(args.voice_id, args.format)
    else:
        sys.exit("--ref-file 로 파일을 주거나, --voice-id 로 API 생성하거나, "
                 "--list-voices 로 먼저 고른다.")

    print(f"\n[2/3] 참조 자체의 음색·대역")
    print("-" * 104)
    rows = [measure(p, p.stem) for p in refs]

    cur = ROOT / "voice_profiles/child_6849/ref_audio.wav"
    if cur.exists():
        print()
        measure(cur, "현재 child 참조")

    if args.synth:
        print(f"\n[3/3] GPT-SoVITS 합성 A/B  (가중치는 서버가 로드한 것 = child_6849)")
        print("-" * 104)
        say = "아빠 많이 졸려 보여, 잠깐 쉬었다 가자."
        for p in refs:
            rows.append(synth_with(p, say, p.stem.replace("ref_", "")))
    else:
        print("\n[3/3] 건너뜀 (--synth 를 주면 실제 합성까지 비교한다)")

    (OUT_DIR / "result.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n산출물: {OUT_DIR}")
    print("판단 기준 — 8k/10k 가 현재 child 참조(8k -56.9dB)보다 크게 높으면 대역 개선이다.")
    print("         단 F0 가 바뀌면 목소리도 바뀐 것이다. 반드시 귀로도 확인할 것.")


if __name__ == "__main__":
    main()
