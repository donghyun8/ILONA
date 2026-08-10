from __future__ import annotations

"""시연 큐 정의 — 시나리오의 로나 대사와 재생 속성.

기본 서비스와 완전히 분리된 모듈이다. 여기 정의는 /api/orin/debug/demo/* 와
~/demo_console.sh 만 읽는다. 기본 동작(감지·개입·대화)은 이 모듈을 모른다.

label 이 LED 를 결정한다 (pico_audio.led_mode_for_kind):
  "voice_reply"  -> 재생 중 고정 점등 (일상 대화)
  그 외          -> 재생 중 빠른 점멸 (경고) - 개입 큐는 "demo_warning"
"""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DemoCue:
    name: str          # 파일명(assets/demo/<name>.wav)이자 API 의 name 파라미터
    key: str           # 콘솔 단축키
    scene: str
    line: str          # 로나 대사 (렌더 요청 원문)
    label: str         # 재생 label -> LED 판정
    fallback_level: int | None  # WAV 미배치 시 폴백할 경고 레벨 (없으면 None)


CUES: tuple[DemoCue, ...] = (
    DemoCue("s1_greeting", "1", "S1", "조심히 운전해 아빠!", "voice_reply", None),
    DemoCue("s2_wake1", "2", "S2", "아빠 일어나.", "demo_warning", 1),
    DemoCue("s2_ack", "3", "S2", "깼으니 다행이야 계속 잘 봐줘.", "voice_reply", None),
    DemoCue("s3_wake2", "4", "S3", "아빠 자지마", "demo_warning", 2),
    DemoCue("s3_wake3", "5", "S3", "아빠 자지말라고!", "demo_warning", 3),
    DemoCue(
        "s3_reststop", "6", "S3",
        "몇분거리에 졸음쉼터 있어 쉬었다가 가", "demo_warning", 3,
    ),
    DemoCue(
        "s3_chat", "7", "S3",
        "아빠 조는거 아니지? 가는 동안 얘기할까?", "voice_reply", None,
    ),
    DemoCue("s3_joke_q", "8", "S3", "세상에서 가장 뜨거운 과일은?", "voice_reply", None),
    DemoCue("s3_joke_a", "9", "S3", "정답!! ㅋㅋㅋㅋ", "voice_reply", None),
)

CUES_BY_NAME = {cue.name: cue for cue in CUES}


def resolve_wav(
    cue: DemoCue,
    asset_dir: Path,
    fallback_wav_paths: dict[int, str] | None,
) -> tuple[Path | None, bool, str | None]:
    """(경로, 폴백사용여부, 실패사유). 대사 WAV -> 없으면 레벨 WAV 폴백.

    폴백은 개입 큐에만 있다 - 대화 큐를 경고 음성으로 대체하면 시연이 이상해지니
    차라리 실패를 돌려줘서 콘솔이 "파일 없음"을 표시하게 한다.
    """
    path = asset_dir / f"{cue.name}.wav"
    if path.is_file():
        return path, False, None
    if cue.fallback_level is not None and fallback_wav_paths:
        fallback = fallback_wav_paths.get(cue.fallback_level)
        if fallback and Path(fallback).is_file():
            return Path(fallback), True, None
    return None, False, "wav_missing"


def inventory(
    asset_dir: Path,
    fallback_wav_paths: dict[int, str] | None,
) -> list[dict]:
    """콘솔 사전점검용 - 큐별 파일 준비 상태."""
    rows = []
    for cue in CUES:
        path, used_fallback, reason = resolve_wav(
            cue, asset_dir, fallback_wav_paths
        )
        rows.append(
            {
                "name": cue.name,
                "key": cue.key,
                "scene": cue.scene,
                "line": cue.line,
                "label": cue.label,
                "ready": path is not None,
                "fallback": used_fallback,
                "reason": reason,
            }
        )
    return rows


# ---------------------------------------------------------------------------
# 시연용 고정 목적지.
#
# 실경로는 GPS -> EC2 추천 -> navigation 블록이지만, 시연에서는 그 사슬 전체가
# 불확실성이다(추천이 stale 로 오거나 EC2 가 죽으면 지도가 blocked 된다).
# 시연 모드에서는 목적지를 여기 박아서 GPS·EC2 없이 항상 같은 곳으로 보낸다.
#
# 앱은 navigation.name 을 네이버지도 목적지/검색어로 쓰므로 이름이 본체이고,
# 좌표는 allowed 판정과 핀 표시에 쓰인다. 바꾸려면 환경변수로:
#   ILONA_DEMO_REST_AREA_NAME / _LAT / _LON / _ETA
import os


def fixed_navigation() -> dict:
    """시연용 navigation 블록. 실제 생산자와 같은 필드 구성."""
    return {
        "allowed": True,
        "name": os.environ.get("ILONA_DEMO_REST_AREA_NAME", "안성휴게소"),
        "spoken_name": os.environ.get("ILONA_DEMO_REST_AREA_NAME", "안성휴게소"),
        "latitude": float(os.environ.get("ILONA_DEMO_REST_AREA_LAT", "37.0089")),
        "longitude": float(os.environ.get("ILONA_DEMO_REST_AREA_LON", "127.2364")),
        "eta_min": int(os.environ.get("ILONA_DEMO_REST_AREA_ETA", "8")),
        "demo_fixed": True,
    }
