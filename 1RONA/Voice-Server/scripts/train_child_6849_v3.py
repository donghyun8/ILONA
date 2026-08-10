"""`child_6849_v3` 학습 — 정답 전사 사용, ASR 단계 없음.

## v2 와의 차이

    전사    Whisper 자동 (11% 오류)  →  **AIHub 정답 라벨**
    무음    앞150/뒤300ms 고정        →  **원본 그대로**
    ASR     8분 소요                  →  **건너뜀** (.list 를 미리 만들어 둠)

epoch 은 v2 와 같게 둔다 (SoVITS 6 / GPT 10). v2 의 문제는 학습량이 아니라
**데이터 정렬**이었으므로, 변수를 하나만 바꿔야 원인을 확인할 수 있다.
스텝 수는 SoVITS 894, GPT 약 1,495 로 기존(91.4초 학습본)보다 훨씬 많다.

## 기존 화자 보존

`child_6849`(운영 중), `child_6849_v2`(실패본) 둘 다 건드리지 않는다.
`child_6849_v3` 로 별도 등록되고 registry 에 항목만 추가된다.

## 참조 오디오

`_pick_reference_clip()` 은 슬라이서 파일명 규격을 기대해서 우리 데이터에 안 맞는다.
여기서는 **길이를 파일에서 직접 읽어** 6초에 가장 가까운 조각을 고른다.
음색 비교용으로 **기존 참조를 쓰는 변형(_ref1)** 도 같이 등록한다 — v2 때는
`ref_text` 가 옛 오타본("가는 날이 없다")이라 그 실험이 무효였다. 이번엔 registry 의
교정본("가는 날이 왔다")을 쓴다.

## 사용

    python scripts/train_child_6849_v3.py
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

PROFILE = "child_6849_v3"
PROFILE_REF1 = "child_6849_v3_ref1"
SPEAKER = "AIHub_아동화자_6849 LEECHAEWON(7세 여아) 정답전사 재학습"
NOTE = ("598발화, AIHub 정답 라벨 전사, 무음 미가공(원본 분포 유지), 피크0.95. "
        "SoVITS 6ep / GPT 10ep. v2 대비 전사오류 11% 제거 + 무음 획일화 해제.")


def pick_reference(slice_dir: Path, list_path: Path):
    text_by = {}
    for line in list_path.read_text(encoding="utf-8").splitlines():
        p = line.strip().split("|")
        if len(p) >= 4:
            text_by[Path(p[0]).name] = p[3].strip()
    cands = []
    for wav in sorted(slice_dir.glob("*.wav")):
        t = text_by.get(wav.name, "")
        if not t:
            continue
        info = sf.info(str(wav))
        d = info.frames / info.samplerate
        if 4.0 <= d <= 9.0:
            cands.append((wav, t, d))
    if not cands:
        raise RuntimeError("참조 후보가 없습니다.")
    cands.sort(key=lambda c: abs(c[2] - 6.0))
    return cands[0]


def register(pid: str, sovits: Path, gpt: Path, ref_audio: Path, ref_text: str, extra: str) -> dict:
    d = vp.PROFILES_DIR / pid
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(sovits, d / "sovits_weight.pth")
    shutil.copy(gpt, d / "gpt_weight.ckpt")
    shutil.copy(ref_audio, d / "ref_audio.wav")
    (d / "ref_text.txt").write_text(ref_text, encoding="utf-8")
    return {
        "profile_id": pid, "speaker_name": SPEAKER,
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "version": vp.VERSION,
        "source_audio": str(ROOT / "voice_profiles" / "raw" / PROFILE),
        "sovits_weight": str(d / "sovits_weight.pth"),
        "gpt_weight": str(d / "gpt_weight.ckpt"),
        "ref_audio": str(d / "ref_audio.wav"), "ref_text": ref_text,
        "train_note": NOTE + " " + extra,
    }


def main() -> int:
    slice_dir = vp.GPT_SOVITS_ROOT / "output" / "slicer_opt" / PROFILE
    list_path = vp.GPT_SOVITS_ROOT / "output" / "asr_opt" / PROFILE / f"{PROFILE}.list"
    wavs = sorted(slice_dir.glob("*.wav"))
    if not wavs or not list_path.exists():
        print("학습 입력이 없습니다. 먼저 scripts/prepare_child_6849_v3.py 를 실행하세요.")
        return 1
    n_lines = len([l for l in list_path.read_text(encoding="utf-8").splitlines() if l.strip()])
    print(f"학습 입력 {len(wavs)}개 / 전사 {n_lines}줄 (AIHub 정답 라벨)\n")

    t0 = time.perf_counter()
    print("=" * 60); print("[1/4] 특징 추출 (1a 텍스트 → 1b HuBERT → 1c semantic)"); print("=" * 60)
    vp._prepare_dataset(list_path, slice_dir, PROFILE)
    print(f"  완료  ({time.perf_counter()-t0:.0f}s)\n")

    # save_every_epoch=2 로 **중간 체크포인트를 모두 남긴다.**
    # 91.4초로 학습하던 때와 달리 52분 데이터에서는 마지막 epoch 이 화자 재현에
    # 가장 좋다는 보장이 없다. 과학습으로 화자 특성이 뭉개질 수도, 덜 학습돼 base prior
    # 가 남을 수도 있어서 **조합으로 비교해야** 한다.
    #   SoVITS  e2 / e4 / e6      (85MB × 3)
    #   GPT     e2 / e4 / e6 / e8 / e10  (155MB × 5)
    # 합쳐 약 1GB. 비교가 끝나면 안 쓰는 것은 지워도 된다.
    print("=" * 60); print("[2/4] SoVITS 파인튜닝 (6 epoch, e2/e4/e6 저장)"); print("=" * 60)
    vp._train_sovits(PROFILE, batch_size=4, total_epoch=6, save_every_epoch=2)
    print(f"  완료  ({time.perf_counter()-t0:.0f}s)\n")

    print("=" * 60); print("[3/4] GPT 파인튜닝 (10 epoch, e2~e10 저장)"); print("=" * 60)
    vp._train_gpt(PROFILE, batch_size=4, total_epoch=10, save_every_epoch=2)
    print(f"  완료  ({time.perf_counter()-t0:.0f}s)\n")

    print("=" * 60); print("[4/4] 체크포인트 확인 · 참조 준비"); print("=" * 60)
    sov = sorted(vp.SOVITS_WEIGHTS_DIR.glob(f"{PROFILE}_e*.pth"))
    gpts = sorted(vp.GPT_WEIGHTS_DIR.glob(f"{PROFILE}-e*.ckpt"))
    print(f"  SoVITS 체크포인트 {len(sov)}개")
    for f in sov: print(f"    {f.name}")
    print(f"  GPT 체크포인트 {len(gpts)}개")
    for f in gpts: print(f"    {f.name}")

    # 참조 후보를 정해두기만 한다. **어떤 체크포인트를 쓸지는 평가 후에 정한다** —
    # 여기서 마지막 것으로 바로 등록하면 비교할 이유가 없어진다.
    ref_wav, ref_text, dur = pick_reference(slice_dir, list_path)
    reg_old = json.loads(vp.REGISTRY_PATH.read_text(encoding="utf-8"))["child_6849"]
    plan = {
        "profile": PROFILE,
        "slice_dir": str(slice_dir),
        "list_path": str(list_path),
        "sovits_ckpts": [str(f) for f in sov],
        "gpt_ckpts": [str(f) for f in gpts],
        "ref_new": {"audio": str(ref_wav), "text": ref_text, "dur": dur},
        "ref_old": {"audio": reg_old["ref_audio"], "text": reg_old["ref_text"].strip()},
    }
    out = ROOT / "voice_profiles" / "raw" / PROFILE / "train_result.json"
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n  참조(신규) {Path(ref_wav).name}  {dur:.2f}s")
    print(f"    {ref_text!r}")
    print(f"  참조(기존) {Path(reg_old['ref_audio']).name}")
    print(f"    {reg_old['ref_text'].strip()!r}")
    print(f"\n  학습 결과 요약 → {out}")
    print(f"  총 소요 {(time.perf_counter()-t0)/60:.1f}분")
    print("\n다음: 체크포인트 조합 비교")
    print("  python scripts/eval_child_6849_v3.py")
    print("  → 최선 조합을 고른 뒤 등록:")
    print("  python scripts/register_child_6849_v3.py --sovits <e?> --gpt <e?> --ref new|old")
    return 0


if __name__ == "__main__":
    sys.exit(main())
