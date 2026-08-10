"""참조 음성이 음색까지 바꾸는지 확인 (임시 검증용).

질문: "어조를 바꾸려고 내 목소리로 참조 음성을 녹음해서 넣으면 되나?"

확인 방법: 아동 화자(child_6849) 가중치를 올려둔 상태에서 참조 음성만 성인 남성
(minjae)으로 바꿔 합성해본다. 결과가 아동 목소리로 유지되면 참조는 어조만 옮기는 것이고,
성인 남성 쪽으로 끌려가면 참조가 음색까지 옮기는 것이다.

    docker exec ilona-voice-ai python scripts/test_ref_timbre_temp.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.generate_level_alerts_temp import synthesize, save  # noqa: E402
from server.config import CACHED_ALERTS_DIR  # noqa: E402
from server.voice_profile import get_profile  # noqa: E402

TEXT = "아빠 눈떠! 눈떠!"


def main() -> int:
    child = get_profile("child_6849")
    minjae = get_profile("minjae")
    out_dir = CACHED_ALERTS_DIR / "ref_timbre_test"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 서버가 이미 child_6849 가중치를 올려둔 상태다(.env의 ILONA_VOICE_PROFILE_ID).
    # 가중치는 그대로 두고 참조 음성만 바꿔 비교한다.
    cases = [
        ("1_child_weights_child_ref", child, "아동 가중치 + 아동 참조 (현재 정상 조합)"),
        ("1_child_weights_minjae_ref",
         {"ref_audio": minjae["ref_audio"], "ref_text": minjae["ref_text"]},
         "아동 가중치 + 성인남성 참조 (참조만 교체)"),
    ]

    for name, prof, desc in cases:
        pcm = synthesize(TEXT, prof, fragment_interval=0.0)
        path = out_dir / f"{name}.wav"
        duration = save(pcm, path)
        print(f"{name:32s} {duration:4.2f}s | {desc}")
        print(f"    참조: {Path(prof['ref_audio']).parent.name}/{Path(prof['ref_audio']).name}")

    print(f"\n출력: {out_dir}")
    print("두 파일을 들어보고 목소리 주인이 바뀌었는지 확인할 것.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
