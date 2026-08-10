"""아재개그 문답 라우터 — LLM 대신 템플릿으로 처리한다.

## 왜 LLM 이 아닌가

시연 대본에 이런 흐름이 있다.

    아빠  "로나야 재밌는 거 해줘"
    로나  "세상에서 가장 뜨거운 과일은?"
    아빠  "천도복숭아"
    로나  "정답!!"

수수께끼를 내고 **답을 채점**하는 건 1.3B 범위 밖이다. 학습시켜도 시연에서 엉뚱한
답을 낼 확률이 높고, 무엇보다 틀렸을 때 되돌릴 방법이 없다. 그래서 문답 전체를
템플릿으로 고정한다.

부수 효과로 지연이 사라진다. `audio_cache` 는 **최종 문장 전체를 키로** 쓰므로,
여기서 내보내는 문자열이 고정이면 자동으로 캐시에 적중한다 (개입 템플릿과 같은 구조).

## 상태를 왜 한 턴만 유지하나

`_pending` 은 "로나가 방금 수수께끼를 냈다"는 사실만 기억한다. 이게 오래 남으면
평상 대화가 채점으로 오인된다 — 아빠가 화제를 바꿨는데 "땡! 정답은…"이 나가는 식이다.
그래서 **바로 다음 턴에만** 유효하고, 소비되면 즉시 지운다.

## 안전 게이트

휴식이 필요한 상황(3·4차 개입)에서는 농담을 걸지 않는다. 졸음 2단계에서 쉬라고
말해야 할 때 수수께끼가 나가면 개입이 무력해진다. 반대로 1단계·평상시에는 허용한다 —
말을 걸어 깨어 있게 하는 것 자체가 목적에 맞는다.
"""

from __future__ import annotations

import random
from typing import Optional

from server.utils.logger import get_logger

logger = get_logger(__name__)

#: 농담을 막는 액션. 이때는 휴식 권고가 우선이다.
_BLOCKING_ACTIONS = frozenset({"STRONG_REST_RECOMMENDATION", "REST_STOP_GUIDANCE"})

#: "재밌는 거 해줘" 류를 잡는 말들. STT 오차를 감안해 짧고 흔한 조각으로 둔다.
_TRIGGERS = ("아재개그", "재밌는", "재미있는", "웃긴", "웃겨", "수수께끼", "퀴즈",
             "문제 내", "문제내", "개그")

#: 답을 아예 모르겠다고 할 때 쓰는 말. 이때만 정답을 공개한다.
_GIVE_UP = ("몰라", "모르겠", "글쎄", "뭐지", "뭘까", "패스", "포기", "안 떠올라", "생각 안")

#: (수수께끼, 정답 후보들, 정답 반응, 정답 공개)
#: 정답 후보는 로그·분석용이다 — 채점은 아래 `handle` 주석대로 관대하게 한다.
_JOKES = (
    ("세상에서 가장 뜨거운 과일은?", ("천도복숭아", "천도", "복숭아"),
     "정답! 아빠 똑똑하다!", "정답은 천도복숭아야, 천도!"),
    ("세상에서 제일 빠른 닭은?", ("후다닥", "후다닭"),
     "정답! 아빠 최고야!", "정답은 후다닥이야, 후다닥!"),
    ("소가 웃으면 뭐게?", ("우하하", "소하하"),
     "정답! 아빠 잘 맞힌다!", "정답은 우하하야, 우하하!"),
    ("바나나가 웃으면?", ("바나나킥", "바나나 킥"),
     "정답! 아빠 대단해!", "정답은 바나나킥이야!"),
    ("도둑이 제일 싫어하는 아이스크림은?", ("누가바", "누가"),
     "정답! 아빠 진짜 잘한다!", "정답은 누가바야, 누가바!"),
)

#: session_id → 방금 낸 수수께끼. 다음 턴에 소비되고 지워진다.
_pending: dict[str, tuple] = {}

#: session_id → 다음에 낼 문제 번호. **무작위가 아니라 순차**로 낸다 —
#: 시연에서 첫 문제가 대본(`_JOKES[0]`, 천도복숭아)으로 고정되어야 하기 때문이다.
_next_index: dict[str, int] = {}


def _blocked(context: Optional[dict]) -> bool:
    if not context:
        return False
    action = context.get("required_action") or context.get("requiredAction")
    return str(action or "").upper() in _BLOCKING_ACTIONS


def handle(session_id: str, user_text: str, context: Optional[dict] = None) -> Optional[str]:
    """아재개그 턴이면 로나가 할 말을 돌려주고, 아니면 None (→ LLM 으로 넘어간다)."""
    text = (user_text or "").strip()
    if not text:
        return None

    # ① 채점 — 직전 턴에 수수께끼를 냈다면 이번 발화는 답이다.
    #
    # **일부러 관대하게 봅니다.** 정확히 맞혔는지 따지면 STT 오인식에 그대로 진다 —
    # 실측에서 "천도복숭아" 가 "3대 복수나" 로 인식돼 정답인데 "땡!" 이 나갔다.
    # 아재개그 채점은 안전과 무관하고, 답을 봐주는 게 아이답기도 하다.
    # 그래서 **뭐라도 답하면 정답**, "모르겠다" 류일 때만 정답을 공개한다.
    pending = _pending.pop(session_id, None)
    if pending is not None:
        _, answers, on_correct, on_reveal = pending
        gave_up = any(g in text for g in _GIVE_UP)
        stripped = text.replace(" ", "")
        exact = any(a.replace(" ", "") in stripped for a in answers)
        logger.info(f"[{session_id}] 아재개그 채점: "
                    f"{'정답공개' if gave_up else '정답'} (정확일치={exact}, 발화={text!r})")
        return on_reveal if gave_up else on_correct

    # ② 출제 — "재밌는 거 해줘" 류가 오면 수수께끼를 낸다.
    if _blocked(context):
        return None
    if not any(t in text for t in _TRIGGERS):
        return None

    idx = _next_index.get(session_id, 0)
    joke = _JOKES[idx % len(_JOKES)]
    _next_index[session_id] = idx + 1
    _pending[session_id] = joke
    logger.info(f"[{session_id}] 아재개그 출제 #{idx + 1}: {joke[0]!r}")
    return joke[0]


def reset(session_id: str) -> None:
    """세션이 끝나거나 다시 시작할 때 상태를 버린다.

    출제 번호도 같이 지운다 — 새 세션은 항상 1번 문제부터 시작해야 시연이 재현된다.
    """
    _pending.pop(session_id, None)
    _next_index.pop(session_id, None)
