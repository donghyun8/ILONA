"""`child_6849_v2` 프로필 학습 — 슬라이싱만 건너뛰고 기존 파이프라인을 그대로 탄다.

## 왜 register_profile() 을 그대로 못 쓰나

`register_profile()` 은 **파일 하나**를 받아 `_slice_audio()` 로 쪼갠다. 우리 데이터는
이미 발화 단위(5~8초)로 잘려 있어서, 슬라이서를 태우면 문장이 다시 쪼개진다.
그래서 슬라이스 출력 디렉터리에 정리본을 미리 넣어두고(prepare_child_6849_v2.py)
**ASR 부터** 태운다. 그 뒤 단계는 원본 함수를 그대로 재사용한다.

## epoch 을 낮춘 이유

기존 기본값(SoVITS 8 / GPT 15)은 **91.4초 기준**이다. 데이터가 52.9분으로 35배가
되면 epoch 당 스텝도 35배라, 같은 epoch 수는 과학습이 아니라 연산 낭비다.
스텝 수를 맞춰 SoVITS 6 / GPT 10 으로 시작한다.

## 기존 화자 보존

`child_6849` 는 건드리지 않는다. `child_6849_v2` 로 별도 등록되고 registry 에
두 항목이 공존한다. 전환은 `.env` 의 `ILONA_DEFAULT_VOICE_PROFILE_ID` 한 줄이다.

## 참조 오디오

`_pick_reference_clip()` 이 자동으로 고르지만, **음색 유지가 최우선**이라
학습 후 기존 참조(`child_6849/ref_audio.wav`)로 교체할지 A/B 로 판단한다.
이 스크립트는 자동 선택본을 그대로 두고, 교체는 검증 뒤에 한다.

## 사용

    python scripts/train_child_6849_v2.py
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from server import voice_profile as vp  # noqa: E402
from server.utils.logger import get_logger  # noqa: E402

logger = get_logger(__name__)

PROFILE = "child_6849_v2"
SPEAKER = "AIHub_아동화자_6849 (재학습, 598발화/52.9분)"


def main() -> int:
    slice_dir = vp.GPT_SOVITS_ROOT / "output" / "slicer_opt" / PROFILE
    wavs = sorted(slice_dir.glob("*.wav"))
    if not wavs:
        print(f"학습 입력이 없습니다: {slice_dir}")
        print("먼저 scripts/prepare_child_6849_v2.py 를 실행하세요.")
        return 1
    print(f"학습 입력 {len(wavs)}개 → {slice_dir}\n")

    t0 = time.perf_counter()

    print("=" * 60); print("[1/5] ASR 라벨링 (faster-whisper large-v3)"); print("=" * 60)
    # 이미 만들어져 있으면 건너뛴다 — 598개에 8분 걸려서, 뒷단계가 실패해 다시 돌릴 때
    # 매번 재전사하면 시간이 낭비된다.
    cached = vp.GPT_SOVITS_ROOT / "output" / "asr_opt" / PROFILE / f"{PROFILE}.list"
    if cached.exists() and cached.stat().st_size > 0:
        list_path = cached
        print(f"  기존 전사 재사용 → {list_path}")
    else:
        list_path = vp._run_asr(slice_dir, PROFILE)
    n_lines = len([l for l in list_path.read_text(encoding="utf-8").splitlines() if l.strip()])
    print(f"  전사 {n_lines}줄 → {list_path}  ({time.perf_counter()-t0:.0f}s)\n")

    print("=" * 60); print("[2/5] 특징 추출 (1a 텍스트 → 1b HuBERT → 1c semantic)"); print("=" * 60)
    vp._prepare_dataset(list_path, slice_dir, PROFILE)
    print(f"  완료  ({time.perf_counter()-t0:.0f}s)\n")

    print("=" * 60); print("[3/5] SoVITS 파인튜닝 (6 epoch)"); print("=" * 60)
    vp._train_sovits(PROFILE, batch_size=4, total_epoch=6, save_every_epoch=3)
    print(f"  완료  ({time.perf_counter()-t0:.0f}s)\n")

    print("=" * 60); print("[4/5] GPT 파인튜닝 (10 epoch)"); print("=" * 60)
    vp._train_gpt(PROFILE, batch_size=4, total_epoch=10, save_every_epoch=5)
    print(f"  완료  ({time.perf_counter()-t0:.0f}s)\n")

    print("=" * 60); print("[5/5] 가중치 수집 · 프로필 등록"); print("=" * 60)
    sovits_weight = vp._latest_weight(vp.SOVITS_WEIGHTS_DIR, f"{PROFILE}_e*.pth")
    gpt_weight = vp._latest_weight(vp.GPT_WEIGHTS_DIR, f"{PROFILE}-e*.ckpt")
    ref_audio_src, ref_text = vp._pick_reference_clip(slice_dir, list_path)

    profile_dir = vp.PROFILES_DIR / PROFILE
    profile_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(sovits_weight, profile_dir / "sovits_weight.pth")
    shutil.copy(gpt_weight, profile_dir / "gpt_weight.ckpt")
    shutil.copy(ref_audio_src, profile_dir / "ref_audio.wav")
    (profile_dir / "ref_text.txt").write_text(ref_text, encoding="utf-8")

    entry = {
        "profile_id": PROFILE,
        "speaker_name": SPEAKER,
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "version": vp.VERSION,
        "source_audio": str(ROOT / "voice_profiles" / "raw" / PROFILE),
        "sovits_weight": str(profile_dir / "sovits_weight.pth"),
        "gpt_weight": str(profile_dir / "gpt_weight.ckpt"),
        "ref_audio": str(profile_dir / "ref_audio.wav"),
        "ref_text": ref_text,
        "train_note": ("598발화/52.9분, ASR자동전사, SoVITS 6ep / GPT 10ep. "
                       "슬라이싱 생략(이미 발화 단위). 앞무음150ms·뒤무음300ms·피크0.95 정규화."),
    }
    registry = {}
    if vp.REGISTRY_PATH.exists():
        registry = json.loads(vp.REGISTRY_PATH.read_text(encoding="utf-8"))
    # 기존 child_6849 는 그대로 둔다 — 키가 다르므로 덮어쓰지 않는다
    registry[PROFILE] = entry
    vp.REGISTRY_PATH.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"  SoVITS : {sovits_weight.name}")
    print(f"  GPT    : {gpt_weight.name}")
    print(f"  참조   : {Path(ref_audio_src).name}")
    print(f"  참조문 : {ref_text!r}")
    print(f"\n등록 완료 → {profile_dir}")
    print(f"registry 항목: {sorted(registry.keys())}")
    print(f"\n총 소요 {(time.perf_counter()-t0)/60:.1f}분")
    print("\n다음: 서버를 띄우고 A/B 검증")
    print("  .env  ILONA_DEFAULT_VOICE_PROFILE_ID=child_6849_v2")
    return 0


if __name__ == "__main__":
    sys.exit(main())
