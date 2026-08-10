from __future__ import annotations

"""카메라 얼굴이 없어도 최신 졸음 판정 코드 경로를 확인하는 간이 테스트."""

import json
import time

import numpy as np

from src.drowsy.metrics import detect_occlusion
from src.drowsy.rule_based import RuleBasedDrowsinessDetector
from src.drowsy.utils import load_config


def main() -> int:
    config = load_config("config/config.yaml")["rule_based"]
    detector = RuleBasedDrowsinessDetector(config)
    frame = np.full((480, 640, 3), 128, dtype=np.uint8)
    points = np.full((478, 2), (320.0, 240.0), dtype=np.float32)

    # 필요한 얼굴 부위가 0 크롭이 되지 않도록 좌표를 분산한다.
    for index in range(478):
        points[index] = (180 + index % 30 * 9, 120 + index // 30 * 12)
    points[33], points[263] = (220, 220), (420, 220)
    points[61], points[291] = (260, 330), (380, 330)
    points[13], points[14] = (320, 320), (320, 340)

    transform = np.eye(4, dtype=np.float32)
    started = time.perf_counter_ns()
    eyes, mouth, diag = detect_occlusion(
        frame, points, config, hand_points=None, pitch=0.0
    )
    status = detector.update(
        points,
        transform=transform,
        eyes_occluded=eyes,
        mouth_occluded=mouth,
        now=time.time(),
    )
    elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
    result = {
        "ok": True,
        "elapsed_ms": round(elapsed_ms, 3),
        "eyes_occluded": eyes,
        "mouth_occluded": mouth,
        "occlusion_diag_keys": sorted(diag),
        "escalation_level": status.escalation_level,
        "new_status_fields": {
            "nod_active": status.nod_active,
            "head_pitch_down_deg": status.head_pitch_down_deg,
            "occluded_drop_duration": status.occluded_drop_duration,
        },
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
