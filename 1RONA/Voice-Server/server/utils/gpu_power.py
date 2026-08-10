"""GPU 전원 상태 확인 — 지연 측정의 전제 조건 검사.

왜 필요한가 (2026-07-31 실측): 이 개발 노트북은 **배터리로 구동되면 GPU 전력 한도가
80W → 35W로 잠기고, 부하 중 SM 클럭이 2,340MHz → 330MHz(최대치의 8%)까지 떨어진다.**
같은 코드·같은 입력으로 STT final이 771ms ↔ 2,400ms로 3배 갈린다.

그동안 이걸 모르고 "머신 처리량 드리프트"로만 기록해서, 전원 상태를 남기지 않은 과거
측정치는 배터리였는지 AC였는지 사후 구분이 불가능하다. 같은 실수를 반복하지 않도록
**측정 스크립트는 시작 시 이 모듈로 전원 상태를 찍고, 배터리면 경고한다.**

발열이나 전력 한도 도달이 아니라 저전력 P-state 문제라서, 온도만 봐서는 안 잡힌다
(실측 당시 52°C, 35W 한도 중 15.6W만 사용).
"""

import subprocess
from typing import Optional

# 적용 전력 한도가 하드웨어 최대의 이 비율보다 낮으면 "전원 제한" 상태로 본다.
# 실측 분리도(2026-07-31, RTX 4070 Laptop / 최대 80W):
#   배터리 구동 : 35W = 44%   ← 클럭이 최대치의 8%까지 떨어짐
#   AC 연결     : 69~80W = 85~100%  (동적 부스트로 변동하므로 100% 고정이 아니다)
# 0.6이면 두 상태가 깨끗하게 갈린다. AC의 변동을 배터리로 오탐하지 않는 값이다.
POWER_CAP_RATIO_THRESHOLD = 0.6


def read_power_state() -> Optional[dict]:
    """nvidia-smi로 전력 한도와 클럭을 읽는다. 실패하면 None (측정을 막지는 않는다)."""
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=name,enforced.power.limit,power.max_limit,clocks.max.sm,"
             "temperature.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip().splitlines()[0]
        parts = [p.strip() for p in out.split(",")]
        enforced = float(parts[1])
        maximum = float(parts[2])
        ratio = enforced / maximum if maximum else 1.0
        return {
            "name": parts[0],
            "enforced_w": enforced,
            "max_w": maximum,
            # 적용 한도가 하드웨어 최대보다 크게 낮으면 전원/절전 정책에 묶인 것이다.
            "power_capped": ratio < POWER_CAP_RATIO_THRESHOLD,
            "cap_ratio": ratio,
            "clocks_max_sm_mhz": float(parts[3]),
            "temp_c": float(parts[4]),
            "vram_used_mb": float(parts[5]),
            "vram_total_mb": float(parts[6]),
        }
    except Exception:
        return None


def format_power_state(state: Optional[dict]) -> str:
    if state is None:
        return "GPU 전원 상태: 확인 실패 (nvidia-smi 없음)"
    line = (
        f"GPU: {state['name']} | 전력 한도 {state['enforced_w']:.0f}W / "
        f"{state['max_w']:.0f}W | VRAM {state['vram_used_mb']:.0f}/{state['vram_total_mb']:.0f}MB | "
        f"{state['temp_c']:.0f}°C"
    )
    if state["power_capped"]:
        line += (
            f"\n  ⚠ 전력 한도가 하드웨어 최대의 {state['cap_ratio'] * 100:.0f}%로 잠겨 있습니다 "
            f"— 배터리 구동일 가능성이 높습니다.\n"
            f"  ⚠ 이 상태의 지연 수치는 신뢰할 수 없습니다 (실측: STT가 최대 3배 느려짐).\n"
            f"  ⚠ 충전기를 연결하고 다시 측정하세요."
        )
    return line


def warn_if_capped(label: str = "") -> bool:
    """전원 상태를 출력하고, 전력이 제한돼 있으면 True를 반환한다."""
    state = read_power_state()
    prefix = f"[{label}] " if label else ""
    print(f"{prefix}{format_power_state(state)}")
    return bool(state and state["power_capped"])
