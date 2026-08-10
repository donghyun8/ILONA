"""
공통 운전 상태 맥락(context) 검증·정규화.

엣지가 `utterance_started`와 함께 보내는 운전 상태 객체를 받아
  1. 타입/스키마를 느슨하게 검증하고 필드명 별칭을 정식 이름으로 통일하고
  2. TTS 어조 선택에 쓸 drowsiness_level을 꺼내준다.

**LLM 프롬프트 렌더는 여기서 하지 않는다.** `context_render.render_context()`가 담당하며,
그 출력 문자열(`[운전 상태] ... ` 한 줄)은 LoRA 학습 조건이라 형식을 바꾸면 안 된다.
이 모듈은 그 앞단의 "쓰레기 입력 방어"만 맡는다.

예시 입력:
    {
      "schema_version": 1,
      "drowsiness_level": 2,
      "previous_drowsiness_level": 1,
      "warning_count_in_episode": 2,
      "conversation_mode": "drowsiness_followup",
      "response_goal": "recommend_rest"
    }

짧은 별칭(`previous_level`, `warning_count`)도 받아서 정식 이름으로 통일한다 —
엣지와 서버 배포 시점이 어긋나도 상태가 조용히 누락되지 않게.

설계 원칙 — **엣지가 뭘 보내든 턴을 죽이지 않는다.**
상태머신이 아직 확정 전이라 필드가 바뀔 수 있으므로, 타입이 안 맞는 필드만 개별적으로
버리고 모르는 필드는 로그만 남긴다. schema_version이 달라도 경고만 남기고 진행한다.
"""

from typing import Any, Optional

from server.config import DRIVING_CONTEXT_ENABLED, DRIVING_CONTEXT_SCHEMA_VERSION
from server.utils.logger import get_logger

logger = get_logger(__name__)

# 필드명 별칭 → 정식 이름. 서술적인 이름을 정식으로 쓰되 짧은 옛 이름도 받는다.
# (context_render.py도 같은 별칭을 이해한다 — 둘 다 고쳐야 짝이 맞는다.)
_FIELD_ALIASES = {
    "previous_level": "previous_drowsiness_level",
    "warning_count": "warning_count_in_episode",
}
_INT_FIELDS = ("drowsiness_level", "previous_drowsiness_level", "warning_count_in_episode")
_STR_FIELDS = ("conversation_mode", "response_goal")

# --- 2026-08-05: trigger + 개입횟수 escalation 모델 (핸드오프 24번 문서) ---
# Orin이 레벨 기반 위험도 판정을 버리고 이 필드들로 전환했다. 경고 강도의 유일한
# 근거는 required_action 이며 intervention_count 에서 파생된다(문서 5절).
_NEW_INT_FIELDS = ("intervention_count", "recovery_clear_count", "management_session_id")
_NEW_STR_FIELDS = (
    "event",                 # DROWSINESS_MANAGEMENT | DROWSINESS_RECONFIRMED
    "required_action",        # INITIAL_ALERT | DIRECT_REMINDER | STRONG_REST_RECOMMENDATION | REST_STOP_GUIDANCE
    "user_response_type",     # DENIES_DROWSINESS | CONTINUES_CONVERSATION 등
    "recovery_state",         # IDLE|WAITING_ACTION|INTERACTION_ACTIVE|ACTION_ACTIVE|OBSERVING|RECOVERED
    "risk_summary",
    "fallback_speech_text",
    "last_user_utterance",
)
_NEW_BOOL_FIELDS = ("management_active",)
_NEW_DICT_FIELDS = ("rest_area", "speech_constraints")
_NEW_LIST_FIELDS = ("recent_assistant_utterances",)
_NEW_FLOAT_FIELDS = ("elapsed_since_trigger_sec",)

# ⚠ 판단 금지 필드 (문서 3절). schema_version 2 컨텍스트에 하위 호환용으로 아직
# 실려 오지만 위험도가 아니다 — accepted_level 은 min(3, intervention_count) 파생값,
# model_level 은 진단용 원시 출력, risk_level 은 accepted_level 복사값이다.
# "모르는 필드" 로그에 섞여 노이즈가 되지 않도록 여기서 명시적으로 버린다.
_LEGACY_IGNORED = frozenset({
    "model_level", "accepted_level", "risk_level",
    "drowsy", "drowsy_ratio", "perclos", "eye_closed_duration_sec",
    "yawning", "nod_active", "face_found", "active_action", "reasons",
})
# 메타 필드 — 검증만 하고 결과에 넣지 않는다.
_META_FIELDS = frozenset({"schema_version", "source", "captured_at"})


def normalize(raw: Any) -> Optional[dict]:
    """엣지가 보낸 context를 검증·정규화한다. 쓸 수 없으면 None을 반환한다.

    반환 dict는 아래 키만 가진다 (없던 필드는 키 자체가 없다):
      drowsiness_level, previous_drowsiness_level, warning_count_in_episode,
      conversation_mode, response_goal"""
    if not DRIVING_CONTEXT_ENABLED or raw is None:
        return None
    if not isinstance(raw, dict):
        logger.warning(f"context가 객체가 아닙니다 (무시): {type(raw).__name__}")
        return None

    schema_version = raw.get("schema_version")
    if schema_version is not None and schema_version != DRIVING_CONTEXT_SCHEMA_VERSION:
        # 배포 시점이 어긋나도 턴은 살린다 — 아는 필드만 쓴다.
        logger.warning(
            f"context schema_version 불일치: 수신={schema_version}, "
            f"서버 기대={DRIVING_CONTEXT_SCHEMA_VERSION} — 아는 필드만 사용합니다."
        )

    # 별칭을 정식 이름으로 통일한다. 정식 이름이 이미 있으면 그쪽을 우선한다.
    canonical: dict = {}
    for key, value in raw.items():
        target = _FIELD_ALIASES.get(key, key)
        if target in canonical and key in _FIELD_ALIASES:
            continue  # 정식 이름이 이미 들어와 있으면 별칭은 버린다
        canonical[target] = value

    result: dict = {}

    for key in _INT_FIELDS:
        value = canonical.get(key)
        if value is None:
            continue
        try:
            result[key] = int(value)
        except (TypeError, ValueError):
            logger.warning(f"context.{key}가 정수가 아닙니다 (무시): {value!r}")

    for key in _STR_FIELDS:
        value = canonical.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            logger.warning(f"context.{key}가 비어있지 않은 문자열이 아닙니다 (무시): {value!r}")
            continue
        result[key] = value.strip()

    # --- trigger 모델 신 필드 (2026-08-05) ---
    for key in _NEW_INT_FIELDS:
        value = canonical.get(key)
        if value is None:
            continue
        try:
            result[key] = int(value)
        except (TypeError, ValueError):
            logger.warning(f"context.{key}가 정수가 아닙니다 (무시): {value!r}")

    for key in _NEW_FLOAT_FIELDS:
        value = canonical.get(key)
        if value is None:  # null 이 정상값이다 (관리 세션 미개시)
            continue
        try:
            result[key] = float(value)
        except (TypeError, ValueError):
            logger.warning(f"context.{key}가 실수가 아닙니다 (무시): {value!r}")

    for key in _NEW_STR_FIELDS:
        value = canonical.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            logger.warning(f"context.{key}가 문자열이 아닙니다 (무시): {value!r}")
            continue
        value = value.strip()
        if value:  # 빈 문자열은 "없음"으로 취급 (last_user_utterance 등이 ""로 온다)
            result[key] = value

    for key in _NEW_BOOL_FIELDS:
        value = canonical.get(key)
        if value is None:
            continue
        if not isinstance(value, bool):
            logger.warning(f"context.{key}가 bool이 아닙니다 (무시): {value!r}")
            continue
        result[key] = value

    for key in _NEW_DICT_FIELDS:
        value = canonical.get(key)
        if value is None:
            continue
        if not isinstance(value, dict):
            logger.warning(f"context.{key}가 객체가 아닙니다 (무시): {value!r}")
            continue
        result[key] = value

    for key in _NEW_LIST_FIELDS:
        value = canonical.get(key)
        if value is None:
            continue
        if not isinstance(value, list):
            logger.warning(f"context.{key}가 배열이 아닙니다 (무시): {value!r}")
            continue
        result[key] = value

    # 아는 필드는 "값이 없어서 result에 안 담긴" 경우(None이나 빈 문자열)에도
    # 모르는 필드로 오해하지 않는다 — elapsed_since_trigger_sec=null,
    # last_user_utterance="" 은 Orin의 정상 평상시 값이다.
    known = (
        set(_INT_FIELDS) | set(_STR_FIELDS) | set(_FIELD_ALIASES.values())
        | set(_NEW_INT_FIELDS) | set(_NEW_STR_FIELDS) | set(_NEW_BOOL_FIELDS)
        | set(_NEW_DICT_FIELDS) | set(_NEW_LIST_FIELDS) | set(_NEW_FLOAT_FIELDS)
    )
    unknown = set(canonical) - known - _META_FIELDS - _LEGACY_IGNORED
    if unknown:
        # 상태머신이 아직 확정 전이라 모르는 필드가 올 수 있다. 버리되 로그는 남긴다.
        logger.info(f"context에 서버가 아직 모르는 필드가 있습니다 (무시함): {sorted(unknown)}")

    return result or None


def drowsiness_level(context: Optional[dict]) -> Optional[int]:
    """TTS 어조 선택용. context가 없거나 단계가 없으면 None."""
    if not context:
        return None
    return context.get("drowsiness_level")
