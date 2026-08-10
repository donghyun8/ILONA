"""Orin 상태머신이 보낸 운전 상태(context)를 LLM 프롬프트 문자열로 렌더링한다.

전송 형식(JSON)과 LLM 주입 형식은 별개다 — 소형 모델(1.3B급)이 raw JSON을
에코하거나 필드 의미를 놓칠 수 있어서, 두 방식을 A/B 비교한다 (2026-07-30 작업 요청):
  natural : "[운전 상태] 현재 졸음 2단계, 직전 1단계, 이번 경고 2회. 응답 목표: 휴식을 권유."
  json    : "[운전 상태] {"drowsiness_level":2, ...}"

스키마 검증은 느슨하게 한다 — Orin 상태머신이 아직 구현 전이라 필드가 바뀔 수
있으므로, 모르는 필드는 무시하고 아는 필드만 렌더한다.
"""

import json
import re
from typing import Optional

from server.config import LLM_CONTEXT_FORMAT
from server.utils.logger import get_logger

logger = get_logger(__name__)

# 상태머신의 response_goal / conversation_mode 값 -> 프롬프트용 한국어.
# 매핑에 없는 값은 원문 그대로 노출한다 (새 값 추가 시 서버 수정 없이도 동작).
_GOAL_KO = {
    "recommend_rest": "휴식을 권유",
    "maintain_recommendation": "휴식 권고를 유지",
    "check_condition": "상태를 가볍게 확인",
    "casual_chat": "일상 대화",
    "acknowledge_recovery": "회복을 반기되 경고는 반복하지 않음",
    "answer_question": "질문에 답변",
}
_MODE_KO = {
    "normal": "일반 대화",
    "drowsiness_followup": "졸음 후속 대화",
}


def _first(context: dict, *names: str):
    """여러 필드명 후보 중 먼저 값이 있는 것을 돌려준다 (필드명 별칭 지원)."""
    for name in names:
        value = context.get(name)
        if value is not None:
            return value
    return None


# --- 2026-08-05: trigger + 개입횟수 escalation 모델 (핸드오프 24번 문서 5절) ---
# required_action 이 경고 강도의 유일한 근거다. 레벨 필드는 판단에 쓰지 않는다.
# INITIAL_ALERT 는 서버 생성 대상이 아니다 — 1차 경고는 Orin 로컬 level1.wav 가
# 즉시 재생되므로, 여기서 강한 지시를 넣으면 평상시 대화까지 경고 톤이 된다.
# ⚠ **명령형으로 쓰지 않는다.** 1.3B는 지시와 발화 내용을 분리하지 못해 지시문을 그대로
# 복사한다 — "권고를 물리지 마" 를 넣었더니 "아빠가 괜찮다는 말은 무시해" 가 나왔다
# (2026-08-05 실측). 그래서 전부 **상황 서술**로만 넣고, 지켜야 할 규칙은 페르소나
# (server/personas/daughter.txt)에 이미 있는 것에 맡긴다.
#
# 쉼터 안내는 여기 넣지 않는다 — build_rest_stop_suffix()가 구조화된 rest_area로
# 조립한다. LLM이 이름/ETA를 문장으로 재생성할 이유가 없고, 확률적으로 누락된다.
# 액션별 **상황의 심각도**만 서술한다. 무엇을 하라는 말은 넣지 않는다.
#
# ⚠ 행동지침을 넣으면 모델이 그걸 발화로 옮긴다. 세 형태를 다 실측했다 (2026-08-05):
#   명령형  "자세를 바로잡도록 분명하게 말해"  → "아빠가 괜찮다는 말은 무시해, …"
#   어조    "차분하지만 단호한 어조가 맞는 …"   → "차분하게 쉬자고 말하는 게 맞아."
#   행동    "지금 필요한 건 자세를 바로잡고 …"  → "자세 바꾸고, 손도 잡고, 지금 바로 멈춰야 해."
# 세 번째(_NEED_KO)는 iv_direct 개선에도 실패했다(0/6). 그래서 전부 제거했다.
#
# 개입 문장(사용자 발화 없는 선제 경고)의 단계 차등화는 **템플릿**이 담당한다
# (_INTERVENTION_POOL). 여기 서술은 **대화 턴**에서 모델이 상황의 무게를 알도록
# 하는 용도이고, 무엇을 할지는 페르소나(daughter.txt 규칙 5)가 결정한다.
#
# 심각도는 "몇 번째 국면인가"로만 표현한다 — 행동을 지시하지 않으면서 단계가 구분된다.
_ACTION_KO = {
    "DIRECT_REMINDER": "경고한 뒤에도 졸음 신호가 다시 잡혔다",
    "STRONG_REST_RECOMMENDATION": "여러 번 경고했는데도 졸음이 계속되고 있다",
    "REST_STOP_GUIDANCE": "졸음이 계속돼 이대로 운전하기 위험한 상태다",
}
_TONE_KO = {
    "firm_but_calm": "차분하지만 단호한",
    "urgent": "급한",
    "gentle": "부드러운",
}
_RESPONSE_KO = {
    "DENIES_DROWSINESS": "운전자는 졸리지 않다고 말했다",
}


def _with_particle(name: str) -> str:
    """받침 유무에 따라 '으로/로'를 붙인다 (죽암휴게소 → 죽암휴게소로)."""
    last = name[-1]
    if "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 == 0:
        return f"{name}로"
    return f"{name}으로"


def build_rest_stop_suffix(context: dict) -> str:
    """REST_STOP_GUIDANCE 응답 뒤에 붙일 쉼터 안내 문장을 조립한다.

    **LLM에 맡기지 않는 이유**: 이름·ETA는 Orin이 구조화된 데이터로 주는 값인데
    1.3B가 문장으로 재생성하면 확률적으로 누락된다(실측). 템플릿으로 조립하면
    "쉼터 안내 누락"이 구조적으로 불가능해진다.

    **available을 봐야 하는 이유**: 방향이 확인되지 않은 휴게소는 운전자 뒤에 있을 수
    있어 Orin이 available=false로 내리는데, 그때도 name에는 값이 남아 있을 수 있다
    (ADR-021 §3-4). name이 아니라 available/direction_confirmed/stale을 봐야 한다.
    쓸 수 없으면 이름 없이 '가까운 쉼터' 수준으로 안내한다 — 안내 자체는 빠뜨리지 않는다."""
    rest = context.get("rest_area")
    usable = (
        isinstance(rest, dict)
        and rest.get("available")
        and rest.get("direction_confirmed")
        and not rest.get("stale")
        and rest.get("name")
    )
    if not usable:
        return "가까운 쉼터로 안내할게."
    name = str(rest["name"]).strip()
    eta = rest.get("eta_min")
    if eta is not None:
        try:
            return f"{name}까지 {round(float(eta))}분이야."
        except (TypeError, ValueError):
            pass
    return f"{_with_particle(name)} 안내할게."


# ────────────────────────── 휴게소 안내 알림 (rest_stop_alert)
# 앱이 푸시알림 + 네이버지도 intent를 보내는 시점에 Jetson 스피커로 함께 나가는 음성.
# 흐름: Orin → EC2(방향 확인·휴게소 확정) → Orin이 앱과 이 서버에 동시 전달.
#
# **LLM을 쓰지 않는다.** 내용이 이름+시간으로 결정적인데, LLM에 맡기면 확률적으로
# 누락·환각한다 (REST_STOP_GUIDANCE에서 실측). 템플릿 풀을 돌려 단조로움만 피한다.
# TTS만 타므로 첫 청크까지 약 1.1초.
_ALERT_WITH_ETA = (
    "{eta}분 거리에 {name} 있대, 쉬었다 가!",
    "{name}까지 {eta}분이야, 거기서 쉬자.",
    "{eta}분만 가면 {name} 나와, 들렀다 가자.",
    "{eta}분 뒤에 {name} 있어, 잠깐 쉬자.",
    "{name} 금방이야, {eta}분이면 도착해, 거기서 쉬어.",
)
_ALERT_NO_ETA = (
    "{name} 있대, 쉬었다 가!",
    "{name} 나오면 들러서 쉬자.",
    "{name} 가서 쉬자.",
)
_ALERT_NO_NAME = (
    "가까운 쉼터로 안내할게, 쉬었다 가.",
    "가까운 쉼터 있어, 거기서 쉬자.",
)
# 연속 호출에서 같은 문구가 반복되지 않게 돌린다. random을 쓰지 않는 이유는
# 테스트에서 재현이 안 되기 때문이다.
_alert_cursor = 0


# ────────────────────────── 개입 문장 템플릿 (intervention_request)
# LLM 대신 쓸 수 있는 결정적 경로. ILONA_INTERVENTION_TEMPLATE_MODE 로 켠다.
#
# **근거** (2026-08-05 실측, bench/eval_v4.py 홀드아웃 17항목 x 3회):
#   v3 baseline / v4 파인튜닝 / v3+액션서술 세 조건 모두 iv_direct 0/6 — 18회 0성공.
#   1.3B가 "졸음 -> 쉬어라" 사전확률을 억제하지 못해 DIRECT_REMINDER(자세 교정)에도
#   휴식 권고를 낸다. 프롬프트에 "지금 필요한 건 자세를 바로잡는 것" 이라고 명시해도
#   "자세 바꾸고, 손도 잡고, 지금 바로 멈춰야 해." 처럼 둘을 합쳐 버린다.
#
# 개입 턴은 **사용자 발화가 없어**(preset_text="") 모델이 조건으로 삼을 입력이
# required_action(3) x event(2) x user_response_type(2) = 12가지 상태뿐이다. 동적
# 데이터가 없는 정형 문구를 확률적 생성에 맡길 이유가 없고, 액션 차등화는 안전
# 임계적이다. 템플릿이면 정의상 100%이고 지연도 LLM을 빼서 2.5초 -> 1.1초가 된다.
#
# ⚠ docs/23 은 "서버 LLM이 required_action 에 맞는 경고 문장 생성"을 명시하므로
#   이 모드는 스펙 이탈이다. Orin 입장에서는 WS 계약·오디오가 동일해 구분되지 않지만
#   팀 합의 사항이라 기본값은 off(LLM 유지)로 둔다.
_INTERVENTION_POOL = {
    # ⚠ "신호 왔어", "눈꺼풀 내려왔어" 같은 기계적·관찰자적 표현은 쓰지 않는다.
    # 딸이 하는 말이어야 한다 (2026-08-05 사용자 지적).
    #
    # 2026-08-08 톤 전면 교체 — 시연 시나리오 기준.
    #   이전 설계는 페르소나 규칙 7("같은 경고를 반복하지 말고 표현을 바꿔서")을 따라
    #   단계마다 완전히 다른 문장을 썼다. 평균 17자에 지시형이라 "설명하는 안내원"에 가깝다.
    #   시연 대본은 반대다 — "아빠 자지마" → "아빠 자지말라고!" 처럼 **같은 말을 반복하면서
    #   세진다.** 실제 아이가 깨울 때 그렇게 하고, 훨씬 자연스럽다.
    #
    #   그래서 규칙 7의 "표현을 바꿔서"는 **단계 간이 아니라 같은 단계 안의 재시도**에만
    #   적용한다(풀 안에서 순환). 단계가 올라갈 때는 오히려 어휘를 이어받아 강화한다.
    #     1차(로컬)  "아빠 일어나"      ← Orin level1.wav
    #     2차        "아빠 자지마"       ← 짧게, 부르듯
    #     3차        "아빠 자지말라고!"  ← 같은 말 + 강조
    #     4차        쉼터 안내
    #   길이도 17자 → 8~13자로 줄였다. 고정비 268ms + 18.6ms/자라 재생도 그만큼 짧아진다.
    "DIRECT_REMINDER": (
        "아빠 자지마.",
        "아빠, 또 졸았어. 자지마.",
        "아빠 눈 감겼어, 자지마.",
        "또 꾸벅했어. 아빠 자지마.",
        "아빠, 지금 졸았잖아. 자지마.",
    ),
    "STRONG_REST_RECOMMENDATION": (
        "아빠 자지말라고!",
        "자지 말라니까, 아빠!",
        "아빠! 진짜 자면 안 돼.",
        "아빠 자지마, 지금 위험해.",
        "안 된다니까! 아빠 자지마.",
    ),
    "REST_STOP_GUIDANCE": (
        "아빠 이러다 큰일 나, 쉬었다 가.",
        "안 되겠어 아빠, 쉬었다 가자.",
        "이대론 못 가, 아빠 쉬어야 해.",
        "아빠, 지금 꼭 쉬었다 가.",
        "더는 안 돼. 쉬었다 가자, 아빠.",
    ),
}
# 운전자가 졸리지 않다고 했을 때(DENIES_DROWSINESS) 쓰는 **전용 풀**.
# 접두사를 붙여 이어쓰면 "괜찮아 보이지 않아, 이제 그냥 못 가, 안전한 곳에 세우고…"
# 처럼 부정이 중복되고 늘어진다(실측). 문장을 처음부터 따로 쓴다.
# 비난하지 않으면서 물러서지 않는 것이 요건이다
# (docs/23 "사용자를 비난하거나 장난스럽게 말하지 않는다" + 페르소나 규칙 5).
#: 운전자가 졸음을 부인했을 때(`user_response_type=DENIES_DROWSINESS`) 쓰는 풀.
#: 2026-08-08 톤 교체 — 위 _INTERVENTION_POOL 과 같은 이유로 짧고 아이답게 바꿨다.
#: 다만 여기서는 **부인을 받아치는 한 마디**가 앞에 붙어야 해서 본 풀보다 조금 길다.
_INTERVENTION_POOL_DENY = {
    "DIRECT_REMINDER": (
        "아니야, 방금 졸았어. 자지마.",
        "괜찮긴, 눈 감겼잖아. 자지마.",
        "아빠 아까 꾸벅했어. 자지마.",
    ),
    "STRONG_REST_RECOMMENDATION": (
        "안 졸리긴! 아빠 자지말라고.",
        "아빠 말 말고 지금 상태를 봐, 자지마.",
        "괜찮은 거 아니야. 아빠 진짜 자면 안 돼.",
    ),
    "REST_STOP_GUIDANCE": (
        "그래도 안 돼, 쉬었다 가.",
        "아빠 생각보다 위험해, 쉬었다 가자.",
        "그냥은 못 가. 아빠 쉬어야 해.",
    ),
}
_intervention_cursor = 0


def build_intervention_text(context: dict) -> Optional[str]:
    """개입 문장을 템플릿 풀에서 조립한다. 해당 액션이 없으면 None.

    쉼터 이름·ETA는 붙이지 않는다 — run_intervention_turn 이
    build_rest_stop_suffix() 로 따로 덧붙인다(REST_STOP_GUIDANCE 한정)."""
    global _intervention_cursor
    action = context.get("required_action")
    denies = context.get("user_response_type") == "DENIES_DROWSINESS"
    pool = (_INTERVENTION_POOL_DENY if denies else _INTERVENTION_POOL).get(action)
    if not pool:
        pool = _INTERVENTION_POOL.get(action)  # deny 풀이 없는 액션은 기본 풀로
    if not pool:
        return None
    _intervention_cursor += 1
    return pool[_intervention_cursor % len(pool)]


def normalize_place_name_for_speech(name: str) -> str:
    """휴게소명을 발화용으로 다듬는다.

    EC2가 주는 이름에는 방향 구분용 괄호가 붙는다 — "망향(부산)휴게소".
    괄호를 그대로 TTS에 넘기면 문자로 읽거나 끊어 읽어 어색하다. 사람도 말할 때는
    "망향휴게소"라고 하므로 괄호와 그 안의 내용을 떼어낸다.
    (원본 이름은 로그/헤더에 남겨 추적 가능하게 한다.)"""
    cleaned = re.sub(r"[（(][^）)]*[）)]", "", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or name.strip()


def build_rest_stop_alert_text(name: Optional[str], eta_min=None,
                               available: Optional[bool] = None) -> str:
    """휴게소 안내 알림 문구를 템플릿 풀에서 조립한다.

    available이 명시적으로 False면 이름을 쓰지 않는다 — 진행 방향이 확인되지 않은
    휴게소는 운전자 뒤에 있을 수 있고, 그때도 name에는 값이 남는다(ADR-021 §3-4).
    호출자(EC2)가 이미 방향을 확정했더라도 계약상 방어해 둔다."""
    global _alert_cursor
    _alert_cursor += 1
    name = normalize_place_name_for_speech(str(name)) if name else ""
    if not name or available is False:
        pool = _ALERT_NO_NAME
        return pool[_alert_cursor % len(pool)]
    eta = None
    if eta_min is not None:
        try:
            eta = round(float(eta_min))
        except (TypeError, ValueError):
            eta = None
    pool = _ALERT_NO_ETA if (eta is None or eta <= 0) else _ALERT_WITH_ETA
    return pool[_alert_cursor % len(pool)].format(name=name, eta=eta)


#: `[상황]` 을 렌더해도 되는 회복 단계. IDLE/RECOVERED/OBSERVING 은 개입이 끝났거나
#: 아직 관찰만 하는 상태라 휴식 권고를 밀어붙일 근거가 없다.
_ACTIVE_RECOVERY_STATES = frozenset({"WAITING_ACTION", "INTERACTION_ACTIVE", "ACTION_ACTIVE"})
_ENDED_RECOVERY_STATES = frozenset({"IDLE", "RECOVERED"})
_ACTIVE_EVENTS = frozenset({"DROWSINESS_MANAGEMENT", "DROWSINESS_RECONFIRMED"})


def _episode_active(context: dict) -> tuple[bool, str]:
    """지금 이 턴이 **실제로 진행 중인 졸음 개입**인지 판정한다. (판정, 근거)

    `required_action` 만 믿으면 안 된다 — 클라이언트가 개입이 끝난 뒤에도 그 값을
    평상 대화 턴에 계속 실어 보내는 것이 2026-08-06 실측으로 확인됐다. 그러면
    졸음 0단계인데도 `[상황]` 줄이 붙어 **모든 응답이 휴식 권고가 된다.**
    실측(같은 입력 "안녕하세요." 3회):

        required_action 없음  → "안녕, 나는 괜찮아." / "잘 잤어?"
        + STRONG_REST         → "아빠는 쉬어야 해." / "경고받았으니 이제 잠깐 세워야 해."
        + REST_STOP_GUIDANCE  → "지금 바로 쉬자." / "위험해, 바로 세우자."

    그래서 `required_action` 을 **독립 신호로 쓰지 않고** 졸음 단계·관리 세션
    상태와 교차 검증한다. 회복이 끝난 상태(IDLE/RECOVERED)는 무조건 억제한다 —
    운전자가 회복했는데 계속 경고하는 것이 그 자체로 결함이다(docs/18 회복 게이트).
    """
    state = context.get("recovery_state")
    if state in _ENDED_RECOVERY_STATES:
        return False, f"recovery_state={state}"

    level = context.get("drowsiness_level")
    if isinstance(level, int) and level >= 1:
        return True, f"drowsiness_level={level}"
    if context.get("management_active") is True:
        return True, "management_active=True"
    if state in _ACTIVE_RECOVERY_STATES:
        return True, f"recovery_state={state}"
    if context.get("event") in _ACTIVE_EVENTS:
        return True, f"event={context.get('event')}"
    return False, f"drowsiness_level={level}, management_active={context.get('management_active')!r}"


def _render_trigger_model(context: dict) -> Optional[str]:
    """trigger 모델 필드를 한 줄로 렌더한다. 해당 필드가 없으면 None.

    ⚠ 내부 수치(intervention_count, recovery_clear_count, elapsed_since_trigger_sec)는
    **프롬프트에 넣지 않는다.** 모델이 숫자를 그대로 읊는 상태 누출이 실측됐고
    (bench/FINDINGS.md §4-⑤), Orin도 speech_constraints.hide_internal_metrics 로
    같은 것을 요구한다. 횟수는 required_action 에 이미 반영돼 있으므로 불필요하다."""
    # 개입 지시는 **2차 이후에만** 만든다 (문서 5절). required_action이 INITIAL_ALERT면
    # 1차 경고이고 Orin 로컬 level1.wav가 즉시 재생되므로 서버 생성 대상이 아니다.
    # 이 게이트가 없으면 평상시 잡담 턴에도 "쉼터로 가자" 류 지시가 붙어 모든 응답이
    # 경고 톤이 된다 (실측으로 확인).
    action = _ACTION_KO.get(context.get("required_action"))
    if not action:
        return None

    # required_action 이 있어도 개입이 진행 중이 아니면 넣지 않는다 (위 docstring).
    active, why = _episode_active(context)
    if not active:
        logger.info(
            f"[상황] 렌더 억제: required_action={context.get('required_action')} 이지만 "
            f"개입 진행 중이 아니다 ({why}). 평상 대화로 처리한다."
        )
        return None

    parts = [action]

    if context.get("event") == "DROWSINESS_RECONFIRMED":
        parts.append("직전 판정에서도 졸음이었다")

    resp = _RESPONSE_KO.get(context.get("user_response_type"))
    if resp:
        parts.append(resp)

    # ⚠ 어조(speech_constraints.tone)는 **프롬프트에 넣지 않는다.**
    # "차분하지만 단호한 어조가 맞는 상황이다" 를 넣었더니 1.3B가 그 형용사를 발화로
    # 옮겼다 — DIRECT_REMINDER 6회 중 5회가 "차분하게 …", "차분하고 단호하게 말해",
    # "차분히, 잠시 쉬었다가 가자고 하자" 처럼 나왔다 (2026-08-05 베이스라인 실측).
    # 명령형을 서술형으로 바꿔도 어휘 복사는 남는다. 어조는 페르소나(daughter.txt)와
    # LoRA가 담당할 몫이고, 턴 컨텍스트에 넣을 정보가 아니다.
    #
    # 직전 발화(recent_assistant_utterances)도 같은 이유로 넣지 않는다. 인용만 해도
    # 모델이 그 문장을 참고 대상이 아니라 이어서 할 말로 취급해 되풀이한다.
    # 반복 회피는 샘플링(temperature 0.7)과 학습 데이터의 표현 다양성으로 해결한다.

    if not parts:
        return None
    # "[상황]"으로 이름을 바꿨다. "[개입 지시]"라는 라벨 자체가 명령 프레임을 만들어
    # 모델이 지시문을 발화로 옮기는 데 기여한다.
    return "[상황] " + ". ".join(parts) + "."


def render_context(context: dict, fmt: Optional[str] = None) -> str:
    """context dict를 LLM user 메시지 앞에 붙일 텍스트로 만든다.

    trigger 모델 필드가 있으면 `[운전 상태]` 줄 **아래에 `[개입 지시]` 줄을 덧붙인다.**
    기존 줄의 문자열은 건드리지 않는다 — LoRA 학습 조건이기 때문이다(config.py 주석).
    다만 줄이 하나 늘어나는 것 자체가 학습 시 프롬프트와 달라지는 것이므로,
    LoRA 성능 재검증이 필요하다 (docs 24번 대응 작업, 팀 확인 대기)."""
    fmt = fmt or LLM_CONTEXT_FORMAT
    if fmt == "json":
        return "[운전 상태] " + json.dumps(context, ensure_ascii=False)

    parts = []
    lv = context.get("drowsiness_level")
    # 필드명 별칭: 서술적인 이름(previous_drowsiness_level / warning_count_in_episode)을
    # 정식으로 쓰되, 짧은 옛 이름도 계속 받는다. 엣지와 서버 배포 시점이 어긋나도
    # 상태가 조용히 누락되지 않게 하기 위함이다.
    # **렌더 결과 문자열은 LoRA 학습 조건이라 바뀌면 안 된다** — 필드명만 넓힌다.
    prev = _first(context, "previous_drowsiness_level", "previous_level")
    wc = _first(context, "warning_count_in_episode", "warning_count")
    if lv is not None:
        parts.append(f"현재 졸음 {lv}단계")
    # 졸음 0단계면 "직전 N단계"를 넣지 않는다 — 회복(RECOVERED)을 **평상 대화와 같이** 다룬다.
    #
    # 2026-08-08: 회복을 별도 상태로 학습시키려다 네 번 같은 실패를 봤다. 표면이 비슷한
    # 발화("안 졸려" vs "이제 안 졸려")에서 1.3B 가 상태 줄을 못 읽고, 학습셋에서 우세한
    # 신호(maintain 의 `쉬어` 79%) 쪽으로 붕괴한다. recovery 비중이 조금만 희석돼도 무너진다.
    #
    #     recovery 비중 19% → 회복 재경고  8%   (v5.2)
    #                   15% →            41%   (v5.3)
    #                   19% →            16%   (v5.5)
    #                   18% →            25%   (v5.6)
    #     통합 렌더      (비중 무관) →      8%   (v5.4, 데이터는 v5.5 와 동일)
    #
    # 평상 대화를 늘릴 때마다 recovery 를 같이 늘려 비중을 저울질해야 하는 구조 자체가
    # 문제였다. 회복 후 다시 졸면 **Orin 트리거가 잡아 개입 템플릿(16ms)이 나간다** —
    # LLM 이 재경고까지 할 이유가 없다. 같은 일을 이중으로 하다 부작용만 났다.
    #
    # 0단계에서 직전 정보를 빼면 IDLE 과 렌더가 같아져 모델이 **발화 내용으로** 구분한다.
    # ("잠 다 깼어" → "다행이야" / "날씨 좋다" → "그러네!")
    # 1단계 이상에서는 남긴다 — 아직 졸음이 있어 직전 추이가 의미 있다.
    #
    # ⚠ 이 문자열은 LoRA 학습 조건이다. 되돌리려면 반드시 재학습해야 한다.
    if prev is not None and lv:
        parts.append(f"직전 {prev}단계")
    if wc:
        parts.append(f"이번 경고 {wc}회")
    mode = _MODE_KO.get(context.get("conversation_mode"))
    goal = _GOAL_KO.get(context.get("response_goal"), context.get("response_goal"))

    line = "[운전 상태] " + (", ".join(parts) if parts else "정보 없음") + "."
    if mode:
        line += f" ({mode})"
    if goal:
        line += f" 응답 목표: {goal}."

    trigger_line = _render_trigger_model(context)
    legacy_empty = not parts and not mode and not goal

    # 레벨 필드가 아예 없는 신 모델 컨텍스트에서는 위 줄이 "정보 없음."뿐이라
    # 프롬프트에 노이즈만 된다. 개입 지시가 있으면 그것만, 없으면 빈 문자열을 돌려
    # 호출부가 아무것도 붙이지 않게 한다 (평상시 잡담 턴이 대부분이라 중요하다).
    if legacy_empty:
        return trigger_line or ""
    if trigger_line:
        return f"{line}\n{trigger_line}"
    return line
