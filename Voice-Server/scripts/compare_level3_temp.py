"""level 3(위급) 문구 후보 비교 (임시 검증용).

cut5가 문구를 실제로 몇 조각으로 자르는지 먼저 보여주고, 후보별로 합성해 비교한다.
    docker exec ilona-voice-ai python scripts/compare_level3_temp.py
"""

import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, "/app/third_party/GPT-SoVITS")

from scripts.generate_level_alerts_temp import synthesize, save  # noqa: E402
from server.config import CACHED_ALERTS_DIR, DEFAULT_VOICE_PROFILE_ID  # noqa: E402
from server.voice_profile import get_profile  # noqa: E402

CANDIDATES = [
    ("a_눈떠_느낌표16", "아빠 눈떠!!!!!!!!!!!!!!!!"),
    ("b_눈떠_느낌표1", "아빠 눈떠!"),
    ("c_눈떠_느낌표3", "아빠 눈떠!!!"),
    ("d_일어나_단문", "아빠 일어나!"),
    ("e_눈떠_반복", "아빠 눈떠! 눈떠!"),
]


def _load_cut5():
    """text_segmentation_method만 파일 경로로 직접 로드한다.

    패키지로 import하면 __init__.py가 TTS.py까지 끌어와 'AR' 모듈을 찾다가 실패한다
    (그 경로는 api_v2.py 프로세스의 PYTHONPATH에서만 유효). 여기 필요한 건 순수 문자열
    분할 함수 하나뿐이라 파일만 따로 읽는다."""
    import importlib.util

    path = "/app/third_party/GPT-SoVITS/GPT_SoVITS/TTS_infer_pack/text_segmentation_method.py"
    spec = importlib.util.spec_from_file_location("_seg", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.cut5


def main() -> int:
    cut5 = _load_cut5()

    print("=== cut5가 실제로 자르는 결과 ===")
    for name, text in CANDIDATES:
        pieces = [p for p in cut5(text).split("\n") if p.strip()]
        print(f"  {name:20s} {len(pieces)}조각  {pieces}")

    profile = get_profile(DEFAULT_VOICE_PROFILE_ID)
    out_dir = CACHED_ALERTS_DIR / "level3_candidates"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"\n=== 합성 ({DEFAULT_VOICE_PROFILE_ID}) → {out_dir} ===")

    for name, text in CANDIDATES:
        start = time.perf_counter()
        pcm = synthesize(text, profile, fragment_interval=0.0)
        path = out_dir / f"{name}.wav"
        duration = save(pcm, path)
        print(f"  {name:20s} {duration:4.2f}s 오디오 ({time.perf_counter() - start:4.1f}s 합성) | {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
