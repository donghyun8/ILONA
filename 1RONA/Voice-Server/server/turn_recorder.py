"""실사용 대화 턴을 학습용 JSONL 로 남긴다.

왜 필요한가 (2026-08-08 확인)
    voice-stream 경로는 **사용자 발화 텍스트를 어디에도 기록하지 않는다.**
    STT 로그는 `결과 길이=7자` 처럼 길이만 남고, latency.log 도 `text_len=9` 뿐이다.
    그 결과 실사용 대화 600턴이 쌓였는데 **학습에 쓸 수 있는 쌍이 0건**이었다.
    (구 REST `/voice` 경로만 `STT='...' LLM='...'` 로 둘 다 남겨서 61쌍이 있다.)

    LoRA 학습 데이터가 사람이 손으로 쓴 110턴뿐인 것이 남은 실패
    (그외·딴소리 28%, 화자 혼동, 회복 응답 불안정)의 유력한 원인인데,
    정작 실사용 대화는 흘려보내고 있었다.

설계
    - 로그 파싱이 아니라 **처음부터 학습 형식**으로 적는다. 나중에 필터·검수만 하면 된다.
    - `context` 를 함께 남긴다. 학습 프롬프트는 `[운전 상태]` 줄을 포함한 프로덕션 형식이어야
      하고(bench/FINDINGS.md §5), context 가 없으면 그 형식을 복원할 수 없다.
    - 파일 I/O 는 턴이 끝난 뒤 한 번, 예외는 전부 삼킨다 — 기록 실패가 대화를 막으면 안 된다.
    - 세션 ID 는 해시로만 남긴다 (원문 보관 불필요).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime
from typing import Optional

from server.config import LOG_DIR
from server.utils.logger import get_logger

logger = get_logger(__name__)

#: 기록 on/off. 개인정보·용량 문제로 끄고 싶을 때를 위해 env 로 뺀다.
ENABLED = os.getenv("ILONA_TURN_RECORD", "true").strip().lower() not in ("0", "false", "no")
#: 하루 한 파일. 날짜별로 갈라야 나중에 기간 단위로 고르기 쉽다.
_DIR = LOG_DIR / "turns"
_lock = threading.Lock()
_warned = False


def _session_key(session_id: Optional[str]) -> str:
    if not session_id:
        return ""
    return hashlib.sha1(session_id.encode("utf-8")).hexdigest()[:12]


def record(
    *,
    session_id: Optional[str],
    user_text: Optional[str],
    assistant_text: Optional[str],
    context: Optional[dict] = None,
    kind: str = "conversation",
    turn_ms: Optional[float] = None,
    audio_sec: Optional[float] = None,
    extra: Optional[dict] = None,
) -> None:
    """한 턴을 JSONL 한 줄로 남긴다. 실패해도 조용히 넘어간다.

    kind: conversation | intervention | rest_stop_alert
          개입·휴게소 안내는 사용자 발화가 없으므로 user_text 가 비어 있다.
          학습 데이터로 쓸 때 대화 턴만 고르려면 이 필드로 거른다.
    """
    global _warned
    if not ENABLED:
        return
    # 양쪽 다 비면 남길 게 없다 (STT 실패 턴 등)
    if not (user_text or "").strip() and not (assistant_text or "").strip():
        return

    row = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "session": _session_key(session_id),
        "kind": kind,
        "user": (user_text or "").strip(),
        "assistant": (assistant_text or "").strip(),
    }
    if context:
        # 판단에 쓰이는 필드만 남긴다. 전체를 넣으면 레거시·진단용 필드까지 섞여
        # 나중에 학습 프롬프트를 복원할 때 무엇이 실제로 쓰였는지 알 수 없다.
        keep = ("drowsiness_level", "previous_drowsiness_level", "warning_count_in_episode",
                "intervention_count", "required_action", "recovery_state", "recovery_clear_count",
                "management_active", "event", "user_response_type", "conversation_mode",
                "response_goal")
        ctx = {k: context[k] for k in keep if context.get(k) is not None}
        if ctx:
            row["context"] = ctx
    if turn_ms is not None:
        row["turn_ms"] = round(float(turn_ms), 1)
    if audio_sec is not None:
        row["audio_sec"] = round(float(audio_sec), 2)
    if extra:
        row.update(extra)

    try:
        _DIR.mkdir(parents=True, exist_ok=True)
        path = _DIR / f"turns-{datetime.now():%Y%m%d}.jsonl"
        line = json.dumps(row, ensure_ascii=False) + "\n"
        with _lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception as e:  # 기록 실패가 대화를 막으면 안 된다
        if not _warned:
            logger.warning(f"턴 기록 실패 (이후 동일 경고는 생략): {e}")
            _warned = True
