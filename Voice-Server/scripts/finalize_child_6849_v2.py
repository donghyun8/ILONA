"""학습된 `child_6849_v2` 가중치를 프로필로 등록한다 (참조 2종).

## 왜 별도 스크립트인가

`train_child_6849_v2.py` 의 마지막 단계에서 `_pick_reference_clip()` 이 실패했다.
**학습 자체는 전부 성공**했고(SoVITS 6ep / GPT 10ep, 가중치 4개 저장됨) 참조 클립
자동 선택만 못 했다. 원인은 파일명 규격이다.

    _, start_s, end_s = wav_path.stem.rsplit("_", 2)     # 슬라이서 출력 규격
    duration = (int(end_s) - int(start_s)) / 32000

슬라이서가 만드는 `이름_시작샘플_끝샘플.wav` 를 기대하는데, 우리 전처리본은
`child_6849_v2_0000.wav` 라 `int("0000")` 은 되지만 `int("v2")` 에서 깨진다.
길이는 파일을 직접 읽으면 되므로 여기서 다시 고른다.

## 참조를 두 벌 만드는 이유

참조 오디오는 **음색·말속도·종결 방식을 지배한다** (이 프로젝트에서 여러 번 확인).
그래서 같은 가중치로도 참조에 따라 결과가 갈린다.

    child_6849_v2        새 데이터에서 고른 참조   → 끝음 개선 기대, 음색 변화 위험
    child_6849_v2_ref1   기존 참조를 그대로 사용   → 음색 유지, 끝음 개선은 제한적

둘 다 만들어 A/B 로 판단한다. 가중치는 동일하고 참조만 다르다.

## 기존 화자 보존

`child_6849` 는 건드리지 않는다. registry 에 항목만 추가된다.

## 사용

    python scripts/finalize_child_6849_v2.py
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from server import voice_profile as vp  # noqa: E402

PROFILE = "child_6849_v2"
PROFILE_REF1 = "child_6849_v2_ref1"
SPEAKER = "AIHub_아동화자_6849 (재학습 598발화/52.9분)"
NOTE = ("598발화/52.9분, ASR자동전사, SoVITS 6ep / GPT 10ep. "
        "슬라이싱 생략(이미 발화 단위). 앞무음150ms·뒤무음300ms·피크0.95 정규화.")


def pick_reference(slice_dir: Path, list_path: Path):
    """6초에 가장 가까운 조각을 참조로 고른다. 길이는 파일에서 직접 읽는다."""
    text_by_name = {}
    for line in list_path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split("|")
        if len(parts) >= 4:
            text_by_name[Path(parts[0]).name] = parts[3].strip()

    cands = []
    for wav in sorted(slice_dir.glob("*.wav")):
        text = text_by_name.get(wav.name, "")
        if not text:
            continue
        info = sf.info(str(wav))
        dur = info.frames / info.samplerate
        if 3.0 <= dur <= 10.0:
            cands.append((wav, text, dur))
    if not cands:
        raise RuntimeError("참조 후보가 없습니다 (전사 매칭 실패).")
    cands.sort(key=lambda c: abs(c[2] - 6.0))
    return cands[0]


def register(profile_id: str, sovits: Path, gpt: Path, ref_audio: Path, ref_text: str,
             note_extra: str) -> dict:
    d = vp.PROFILES_DIR / profile_id
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(sovits, d / "sovits_weight.pth")
    shutil.copy(gpt, d / "gpt_weight.ckpt")
    shutil.copy(ref_audio, d / "ref_audio.wav")
    (d / "ref_text.txt").write_text(ref_text, encoding="utf-8")
    return {
        "profile_id": profile_id,
        "speaker_name": SPEAKER,
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "version": vp.VERSION,
        "source_audio": str(ROOT / "voice_profiles" / "raw" / PROFILE),
        "sovits_weight": str(d / "sovits_weight.pth"),
        "gpt_weight": str(d / "gpt_weight.ckpt"),
        "ref_audio": str(d / "ref_audio.wav"),
        "ref_text": ref_text,
        "train_note": NOTE + " " + note_extra,
    }


def main() -> int:
    slice_dir = vp.GPT_SOVITS_ROOT / "output" / "slicer_opt" / PROFILE
    list_path = vp.GPT_SOVITS_ROOT / "output" / "asr_opt" / PROFILE / f"{PROFILE}.list"
    sovits = vp._latest_weight(vp.SOVITS_WEIGHTS_DIR, f"{PROFILE}_e*.pth")
    gpt = vp._latest_weight(vp.GPT_WEIGHTS_DIR, f"{PROFILE}-e*.ckpt")
    print(f"SoVITS : {sovits.name}")
    print(f"GPT    : {gpt.name}\n")

    # ① 새 데이터에서 고른 참조
    ref_wav, ref_text, dur = pick_reference(slice_dir, list_path)
    print(f"[{PROFILE}] 새 참조")
    print(f"  {ref_wav.name}  {dur:.2f}s")
    print(f"  텍스트: {ref_text!r}")
    e1 = register(PROFILE, sovits, gpt, ref_wav, ref_text, "참조=새 데이터에서 자동 선택.")

    # ② 기존 화자의 참조를 그대로 (음색 유지용)
    old_dir = vp.PROFILES_DIR / "child_6849"
    old_ref = old_dir / "ref_audio.wav"
    old_text = (old_dir / "ref_text.txt").read_text(encoding="utf-8").strip()
    print(f"\n[{PROFILE_REF1}] 기존 참조 재사용")
    print(f"  {old_ref.name}")
    print(f"  텍스트: {old_text!r}")
    e2 = register(PROFILE_REF1, sovits, gpt, old_ref, old_text,
                  "참조=기존 child_6849 것 그대로(음색 유지용).")

    registry = json.loads(vp.REGISTRY_PATH.read_text(encoding="utf-8")) \
        if vp.REGISTRY_PATH.exists() else {}
    registry[PROFILE] = e1
    registry[PROFILE_REF1] = e2
    vp.REGISTRY_PATH.write_text(json.dumps(registry, ensure_ascii=False, indent=2),
                                encoding="utf-8")

    print(f"\n등록 완료")
    print(f"  registry 항목: {sorted(registry.keys())}")
    print(f"  기존 child_6849 보존: {'child_6849' in registry}")
    print("\n다음: A/B 검증 (서버 없이 TTS 프로세스만 띄워서 비교)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
