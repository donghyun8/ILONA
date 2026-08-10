"""
클라이언트별 세션/대화 히스토리 관리.

세션 히스토리는 프로세스 메모리에만 보관한다 (재시작 시 초기화됨 —
영속화가 필요해지면 이후 STEP에서 별도로 검토).
"""

from typing import Dict, List

from server.config import LLM_HISTORY_MAX_TURNS
from server.utils.logger import get_logger

logger = get_logger(__name__)

_sessions: Dict[str, List[dict]] = {}


def create_session(session_id: str) -> None:
    """새 세션을 생성하고 대화 히스토리를 초기화한다."""
    _sessions[session_id] = []
    logger.info(f"세션 생성: {session_id}")


def get_history(session_id: str) -> list:
    """세션의 최근 N턴(config.LLM_HISTORY_MAX_TURNS) 슬라이딩 윈도우 히스토리를 반환한다."""
    return _sessions.setdefault(session_id, [])


def append_turn(session_id: str, role: str, text: str) -> None:
    """세션 히스토리에 한 턴을 추가하고, 최근 N턴을 넘으면 오래된 턴부터 잘라낸다."""
    history = _sessions.setdefault(session_id, [])
    history.append({"role": role, "content": text})
    max_messages = LLM_HISTORY_MAX_TURNS * 2  # user+assistant 합쳐 N턴
    if len(history) > max_messages:
        del history[: len(history) - max_messages]


def reset_history(session_id: str) -> None:
    """이벤트(졸음 알림) 종료 시 세션 히스토리를 리셋한다."""
    _sessions[session_id] = []
    logger.info(f"세션 히스토리 리셋: {session_id}")
