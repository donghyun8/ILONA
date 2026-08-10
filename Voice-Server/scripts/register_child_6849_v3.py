"""비교에서 고른 체크포인트 조합을 프로필로 등록한다.

`eval_child_6849_v3.py` 가 추천한(또는 귀로 고른) SoVITS/GPT 조합과 참조를 지정해
`voice_profiles/child_6849_v3/` 로 묶는다. **기존 화자는 건드리지 않는다.**

## 사용

    # 비교 스크립트가 출력한 경로를 그대로 붙여넣는다
    python scripts/register_child_6849_v3.py \
        --sovits ".../child_6849_v3_e4_s596.pth" \
        --gpt    ".../child_6849_v3-e6.ckpt" \
        --ref old

    --ref old   기존 child_6849 참조 (음색 유지 우선)
    --ref new   v3 자체 참조 (데이터 정합 우선)

등록 후 전환은 `.env` 한 줄이다.

    ILONA_VOICE_PROFILE_ID=child_6849_v3

되돌리려면 `child_6849` 로 바꾸고 서버를 재시작하면 된다.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from server import voice_profile as vp  # noqa: E402

PROFILE = "child_6849_v3"
RESULT = ROOT / "voice_profiles" / "raw" / PROFILE / "train_result.json"


def main() -> int:
    ap = argparse.ArgumentParser(description="선택한 체크포인트 조합 등록")
    ap.add_argument("--sovits", required=True)
    ap.add_argument("--gpt", required=True)
    ap.add_argument("--ref", choices=["old", "new"], default="old")
    ap.add_argument("--profile-id", default=PROFILE, help="다른 이름으로 등록하고 싶을 때")
    args = ap.parse_args()

    sov, gpt = Path(args.sovits), Path(args.gpt)
    for p in (sov, gpt):
        if not p.exists():
            print(f"파일이 없습니다: {p}")
            return 1
    if not RESULT.exists():
        print(f"학습 결과가 없습니다: {RESULT}")
        return 1
    plan = json.loads(RESULT.read_text(encoding="utf-8"))
    ref = plan["ref_old"] if args.ref == "old" else plan["ref_new"]
    ref_a, ref_t = Path(ref["audio"]), ref["text"]
    if not ref_a.exists():
        print(f"참조 오디오가 없습니다: {ref_a}")
        return 1

    pid = args.profile_id
    d = vp.PROFILES_DIR / pid
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(sov, d / "sovits_weight.pth")
    shutil.copy(gpt, d / "gpt_weight.ckpt")
    shutil.copy(ref_a, d / "ref_audio.wav")
    (d / "ref_text.txt").write_text(ref_t, encoding="utf-8")

    entry = {
        "profile_id": pid,
        "speaker_name": "AIHub_아동화자_6849 LEECHAEWON(7세 여아) 정답전사 재학습",
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "version": vp.VERSION,
        "source_audio": str(ROOT / "voice_profiles" / "raw" / PROFILE),
        "sovits_weight": str(d / "sovits_weight.pth"),
        "gpt_weight": str(d / "gpt_weight.ckpt"),
        "ref_audio": str(d / "ref_audio.wav"),
        "ref_text": ref_t,
        "train_note": (f"598발화/52.6분, AIHub 정답 라벨 전사, 앞무음 100ms·뒤무음 400ms 상한, "
                       f"피크0.95. 선택 체크포인트 SoVITS={sov.name} GPT={gpt.name}, 참조={args.ref}."),
    }
    registry = json.loads(vp.REGISTRY_PATH.read_text(encoding="utf-8")) if vp.REGISTRY_PATH.exists() else {}
    registry[pid] = entry
    vp.REGISTRY_PATH.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"등록 완료 → {d}")
    print(f"  SoVITS : {sov.name}")
    print(f"  GPT    : {gpt.name}")
    print(f"  참조   : {args.ref}  {ref_a.name}")
    print(f"    {ref_t!r}")
    print(f"\n  registry: {sorted(registry.keys())}")
    print(f"  기존 child_6849 보존: {'child_6849' in registry}")
    print(f"\n적용:  .env  ILONA_VOICE_PROFILE_ID={pid}")
    print(f"원복:  .env  ILONA_VOICE_PROFILE_ID=child_6849")
    return 0


if __name__ == "__main__":
    sys.exit(main())
