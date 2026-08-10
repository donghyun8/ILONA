"""테스트가 참조하는 저장소 밖 경로를 한 곳에서 해석한다.

절대경로(`/home/orin/...`)를 테스트마다 박아두면 두 가지로 깨진다:

  - import 시점에 쓰면 다른 머신에서 모듈 전체가 error 로 잡힌다(skip 이 아니다)
  - setUp 에서 가드하면 실패는 면하지만, edge2server 가 다른 위치에 있는
    머신에서는 검증이 조용히 사라진다

런타임이 쓰는 것과 같은 환경변수를 먼저 보고, 없으면 흔한 위치를 순서대로 본다.
그래서 포팅한 머신에서도 경로만 맞으면 테스트가 실제로 돈다.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _resolve(env_name: str, marker: str, *names: str) -> Path:
    override = os.environ.get(env_name, "").strip()
    candidates = []
    if override:
        candidates.append(Path(override).expanduser())
    for name in names:
        candidates += [REPO_ROOT.parent / name, Path.home() / name]
    for candidate in candidates:
        if (candidate / marker).exists():
            return candidate
    return candidates[0] if candidates else REPO_ROOT.parent / names[0]


def edge_voice_root() -> Path:
    """edge2server(음성 캡처) 저장소 경로."""
    return _resolve(
        "ILONA_EDGE_VOICE_ROOT", "voice_stream_protocol.py", "edge2server"
    )


def frontend_dist() -> Path:
    """빌드된 프론트엔드 dist 경로."""
    return _resolve(
        "ILONA_FRONTEND_DIST", "index.html", "irona-frontend-dist"
    )


def pico_firmware() -> Path:
    """Pico 펌웨어 main.py 경로.

    펌웨어는 MCU 쪽으로 분리해 제출한다. 저장소 안에 있으면 그것을 쓰고,
    없으면 형제 디렉터리에서 찾는다. 어디에도 없으면 존재하지 않는 경로를
    돌려주고, 호출하는 테스트가 skip 한다 — 펌웨어가 분리됐다는 이유로
    호스트 쪽 프로토콜 테스트까지 error 로 잡히면 안 된다.
    """
    override = os.environ.get("ILONA_PICO_FIRMWARE", "").strip()
    candidates = []
    if override:
        candidates.append(Path(override).expanduser())
    candidates.append(REPO_ROOT / "firmware" / "pico" / "main.py")
    for name in ("Pico", "pico", "MCU", "firmware"):
        base = REPO_ROOT.parent / name
        candidates += [base / "firmware" / "pico" / "main.py", base / "main.py"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


EDGE_VOICE_ROOT = edge_voice_root()
FRONTEND_DIST = frontend_dist()
PICO_FIRMWARE = pico_firmware()
