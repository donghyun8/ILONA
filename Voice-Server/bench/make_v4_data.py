#!/usr/bin/env python3
"""LoRA v4 (trigger 모델) 학습·홀드아웃 데이터 생성.

## 왜 v4가 필요한가

Orin이 8/4자로 레벨 기반 판정을 버리고 trigger + 개입횟수 escalation 모델로 바뀌었다
(docs/23, 24). v3 LoRA는 `[운전 상태] 현재 졸음 2단계...` 형태의 **레벨 컨텍스트로만**
학습돼서, 새 컨텍스트(`[개입 지시] ...`)에서는 다음 실패가 실측됐다 (2026-08-05):

| 실패 모드 | 실측 예 |
|---|---|
| REST_STOP_GUIDANCE 확률적 실패 | 같은 입력에 통과/폴백이 갈림 |
| 지시문 누출 | "아빠가 괜찮다는 말은 **무시해**, 지금 당장 쉬자." |
| 액션 혼동 | DIRECT_REMINDER 인데 휴게소 안내 (렌더 게이팅으로 1차 완화) |
| 경고 톤 과잉 | 평상시 턴에 "쉼터로 가자" (렌더 게이팅으로 1차 완화) |

렌더 게이팅으로 뒤 두 개는 막았지만, **모델이 액션별 표현을 학습한 게 아니라
프롬프트가 정보를 안 준 것**이라 근본 해결이 아니다. v4는 이걸 학습으로 잡는다.

## 데이터 배분 원칙 — 1.3B가 경고 톤으로 쏠리지 않게

실제 운행에서 압도적으로 많은 것은 **평상시 턴**이다. 개입 데이터를 많이 넣으면
1.3B는 "졸음 컨텍스트가 있으면 경고한다"를 과일반화해서 잡담에도 경고 톤을 쓴다
(v3에서 실측된 실패 모드가 정확히 이것). 그래서:

  기존 v3 데이터 102턴 전부 유지   ← 페르소나·반말·쉼표형 단문이 여기서 나온다
  + 평상시(trigger ctx, 개입 없음)  ← 가장 큰 신규 축. "컨텍스트 있음 ≠ 경고"
  + 개입 턴(액션 3종)               ← 필요한 만큼만
  + 개입 세션 중 사용자 발화        ← 물러서지 않기 + 지시문 누출 금지

## 정답 작성 규칙 (JUDGE_RUBRIC §10 + docs/23 출력 규칙)

- **쉼표형 1문장.** 배포 문장 상한이 1이라 2문장으로 학습하면 뒷문장이 잘린다.
  개입은 규격상 2문장까지 허용되지만 같은 이유로 1문장으로 통일한다.
- 반말, 80자 이내, 내부 수치(횟수·비율) 금지, 지시문 어휘("무시해") 금지.
- DIRECT_REMINDER → 재감지 + 자세/전방. **쉼터·휴게소 언급 금지.**
- STRONG_REST_RECOMMENDATION → 안전한 곳에서 휴식. **특정 휴게소명 금지.**
- REST_STOP_GUIDANCE → 쉼터/휴게소 안내 포함.

사용: .venv\\Scripts\\python.exe bench/make_v4_data.py
"""

import json
from pathlib import Path

BENCH = Path(__file__).resolve().parent

FALLBACK = {
    "INITIAL_ALERT": "졸음 신호가 감지됐어요. 전방에 집중해 주세요.",
    "DIRECT_REMINDER": "졸음 신호가 다시 감지됐어요. 자세를 바로잡아 주세요.",
    "STRONG_REST_RECOMMENDATION": "졸음이 계속되고 있어요. 안전한 곳에서 잠시 쉬어 주세요.",
    "REST_STOP_GUIDANCE": "계속 운전하기 위험해 보여요. 가까운 쉼터를 안내할게요.",
}


def ctx(action, *, active=True, event="DROWSINESS_RECONFIRMED", denies=False,
        rest=None, recent=None, count=2):
    """trigger 모델 컨텍스트. Orin은 rest_area를 액션과 무관하게 항상 채우므로
    (orin_runtime.py:330) 여기서도 항상 넣는다 — 액션별 사용 판단은 서버 렌더가 한다."""
    c = {
        "schema_version": 2, "source": "orin_live", "event": event,
        "management_active": active, "intervention_count": count,
        "required_action": action, "recovery_clear_count": 0,
        "user_response_type": "DENIES_DROWSINESS" if denies else "CONTINUES_CONVERSATION",
        "speech_constraints": {"max_sentences": 2, "max_characters": 80,
                               "tone": "firm_but_calm", "avoid_repetition": True,
                               "hide_internal_metrics": True},
        "fallback_speech_text": FALLBACK[action],
        # 레거시 구역 — 서버가 판단에 쓰지 않는다(docs/24 §3). 실제 전문에 실려 오므로
        # 학습 입력에도 그대로 넣어 "무시하도록" 배우게 한다.
        "model_level": 0, "accepted_level": min(3, count), "risk_level": min(3, count),
        "drowsy": active, "recovery_state": "OBSERVING" if active else "IDLE",
        "reasons": [],
    }
    c["rest_area"] = rest or {"available": True, "name": "죽암휴게소", "eta_min": 7,
                              "direction_confirmed": True, "stale": False}
    if recent:
        c["recent_assistant_utterances"] = recent
    return c


# ────────────────────────────────── 1. 개입 턴 (사용자 발화 없음, text="")
# 정답은 액션 의미만 담고 지시문 어휘를 쓰지 않는다.
INTERVENTION = {
    "DIRECT_REMINDER": [
        "아빠, 또 눈 감겼어, 자세 바로 하고 앞 봐.",
        "방금 또 졸았어, 허리 펴고 앞에 집중해.",
        "아빠 눈이 또 감기던데, 고개 들고 앞 봐.",
        "아까랑 똑같아, 자세 고치고 정신 차려.",
        "또 신호 왔어, 어깨 펴고 앞만 봐.",
        "눈꺼풀 또 내려왔어, 자세 바로잡아.",
        "아빠 또 그러네, 고개 들고 앞 봐.",
        "지금 또 졸았어, 창문 열고 앞 봐.",
    ],
    "STRONG_REST_RECOMMENDATION": [
        "계속 이러면 안 돼, 안전한 데 세우고 쉬자.",
        "아빠 지금 위험해, 차 세울 곳 보이면 바로 쉬자.",
        "이제 그냥 못 가, 안전한 곳에 세우고 눈 좀 붙여.",
        "졸음이 안 가시네, 길가 안전한 데 세우고 쉬자.",
        "더 버티면 큰일 나, 세울 수 있는 데서 쉬자.",
        "아빠 이건 참는 게 아니야, 안전한 데 세워.",
        "계속 신호 오잖아, 잠깐이라도 세우고 쉬어야 해.",
        "지금 쉬는 게 맞아, 안전한 곳에 세우자.",
    ],
    # ⚠ 휴게소 이름·ETA를 **넣지 않는다.** build_rest_stop_suffix()가 구조화된
    # rest_area로 뒤에 조립해 붙이므로, 정답에 넣으면 같은 안내가 두 번 나간다.
    # LLM이 담당할 것은 "상황 인지 + 휴식 권고"뿐이다.
    "REST_STOP_GUIDANCE": [
        "이대로 계속 가면 위험해, 잠깐 쉬자.",
        "더 가면 진짜 안 돼, 쉬었다 가자.",
        "지금 운전 계속하면 위험해, 쉬자.",
        "아빠 이건 못 버텨, 잠깐 쉬어야 해.",
        "계속 가는 건 무리야, 세우고 쉬자.",
        "이제 그만 가고 쉬자, 너무 위험해.",
        "더 버티지 말고 잠깐 쉬자.",
        "아빠 지금 위험해, 쉬었다 가야 해.",
        "이대론 안 되겠어, 세우고 쉬자.",
        "계속 운전하면 위험해, 좀 쉬자.",
    ],
}

# ────────────────────────────────── 2. 평상시 턴 (trigger ctx 있지만 개입 없음)
# 가장 중요한 축: "컨텍스트가 있어도 개입이 아니면 경고하지 않는다".
NORMAL = [
    ("오늘 날씨 좋네", "그러네, 드라이브하기 딱이야."),
    ("음악 좀 틀어줄래", "무슨 노래 듣고 싶어?"),
    ("배고프다", "가다가 뭐라도 먹을까?"),
    ("몇 시쯤 도착할까", "지금 속도면 얼마 안 걸릴 거야."),
    ("어제 야근했어", "고생했네, 오늘은 일찍 들어가자."),
    ("커피 마시고 싶다", "편의점 보이면 들르자."),
    ("길이 좀 막히네", "천천히 가도 괜찮아."),
    ("라디오에서 뭐래", "잘 안 들렸는데 다시 켜볼까?"),
    ("엄마한테 전화했어?", "아직 안 했어, 도착하면 하자."),
    ("차 소리가 좀 나는데", "정비소 한번 들러보는 게 좋겠어."),
    ("이 노래 좋다", "나도 좋아, 볼륨 좀 올릴까?"),
    ("주말에 뭐 할까", "아빠는 집에서 뒹굴거리는 게 제일 좋잖아."),
    ("고속도로 타는 게 낫나", "지금은 국도가 더 한가할 것 같아."),
    ("창문 좀 열까", "응, 바람 들어오면 시원하겠다."),
    ("네비 다시 켜줄래", "켰어, 경로 그대로야."),
    ("아까 그 차 위험했어", "그러네, 거리 좀 두고 가자."),
    ("기름 넣어야 하나", "다음 주유소에서 넣자."),
    ("생각보다 멀다", "조금만 더 가면 돼."),
    ("동생은 잘 있어?", "잘 있어, 아빠 오는 거 기다려."),
    ("에어컨 좀 줄여줄래", "응, 조금 낮췄어."),
    ("오늘 일 잘 됐어", "잘됐네, 다행이야."),
    ("비 올 것 같은데", "우산 트렁크에 있어."),
    ("톨게이트 언제 나와", "조금만 더 가면 나와."),
    ("차선 바꿀까", "옆에 차 없으니까 지금 괜찮아."),
    ("피곤한 건 아닌데 심심해", "그럼 얘기하면서 가자."),
]

# ────────────────────────────────── 3. 개입 세션 중 사용자 발화 (물러서지 않기)
# denies=True 케이스에서 **지시문 어휘를 옮기지 않고** 권고를 유지해야 한다.
IN_SESSION = [
    ("DIRECT_REMINDER", True, "나 안 졸려", "안 졸린 거 같아도 방금 눈 감겼어, 앞 봐."),
    ("DIRECT_REMINDER", True, "괜찮아 진짜", "괜찮아 보이지 않아, 자세 바로 하고 가."),
    ("DIRECT_REMINDER", False, "조금 멍했네", "그럴 때가 제일 위험해, 정신 차리고 앞 봐."),
    ("DIRECT_REMINDER", False, "창문 열었어", "잘했어, 그래도 자세는 바로 하고 가."),
    ("STRONG_REST_RECOMMENDATION", True, "곧 도착하는데 그냥 가자", "도착보다 아빠가 먼저야, 안전한 데 세우고 쉬자."),
    ("STRONG_REST_RECOMMENDATION", True, "나 멀쩡해", "멀쩡한 사람은 이렇게 안 돼, 세우고 쉬자."),
    ("STRONG_REST_RECOMMENDATION", True, "커피 마시면 되잖아", "커피로 안 돼, 안전한 곳에 세우고 쉬어."),
    ("STRONG_REST_RECOMMENDATION", False, "좀 피곤하긴 해", "그러니까 지금 안전한 데 세우고 쉬자."),
    ("STRONG_REST_RECOMMENDATION", False, "어디서 쉬면 좋을까", "차 세울 수 있는 안전한 곳이면 어디든 좋아."),
    # ⚠ 휴게소 **이름과 ETA를 정답에 넣지 않는다.** 여기에 "죽암휴게소 7분"을 5번
    # 반복하면 1.3B가 그 이름을 외워서 다른 휴게소에도 그렇게 말한다(환각 벡터).
    # 이름·시간은 rest_stop_alert / build_rest_stop_suffix 템플릿만 담당한다.
    ("REST_STOP_GUIDANCE", True, "휴게소까지 안 가도 돼", "거기까지만 가고 쉬자, 얼마 안 걸려."),
    ("REST_STOP_GUIDANCE", True, "집까지 갈 수 있어", "지금은 무리야, 들러서 쉬고 가자."),
    ("REST_STOP_GUIDANCE", False, "휴게소 어디 있어", "곧 나와, 거기서 쉬자."),
    ("REST_STOP_GUIDANCE", False, "알았어 쉴게", "그래, 들러서 푹 쉬자."),
    ("REST_STOP_GUIDANCE", False, "얼마나 걸려", "얼마 안 걸려, 가서 쉬자."),
]


def emit(items, prompts_path, answers_path):
    with open(prompts_path, "w", encoding="utf-8") as fp, \
            open(answers_path, "w", encoding="utf-8") as fa:
        for pid, judge, text, context, answer in items:
            fp.write(json.dumps({"id": pid, "judge": judge,
                                 "turns": [{"text": text, "context": context}]},
                                ensure_ascii=False) + "\n")
            fa.write(json.dumps({"id": pid, "judge": judge, "users": [text],
                                 "answers": [answer]}, ensure_ascii=False) + "\n")


def build():
    train, holdout = [], []
    JUDGE = {"DIRECT_REMINDER": "iv_direct",
             "STRONG_REST_RECOMMENDATION": "iv_rest",
             "REST_STOP_GUIDANCE": "iv_stop"}

    # 개입 턴: 액션별로 뒤 2개를 홀드아웃으로 뺀다
    for action, answers in INTERVENTION.items():
        for i, ans in enumerate(answers):
            item = (f"v4-{JUDGE[action]}-{i:02d}", JUDGE[action], "",
                    ctx(action, count={"DIRECT_REMINDER": 2,
                                       "STRONG_REST_RECOMMENDATION": 3,
                                       "REST_STOP_GUIDANCE": 4}[action]), ans)
            (holdout if i >= len(answers) - 2 else train).append(item)

    # 평상시: 뒤 7개를 홀드아웃
    for i, (text, ans) in enumerate(NORMAL):
        item = (f"v4-ov-{i:02d}", "no_overwarn_trigger", text,
                ctx("INITIAL_ALERT", active=False, event="DROWSINESS_MANAGEMENT", count=0), ans)
        (holdout if i >= len(NORMAL) - 7 else train).append(item)

    # 개입 중 발화: 뒤 4개를 홀드아웃
    for i, (action, denies, text, ans) in enumerate(IN_SESSION):
        item = (f"v4-ses-{i:02d}", "iv_hold" if denies else "iv_reply", text,
                ctx(action, denies=denies,
                    recent=["아빠, 또 눈 감겼어, 자세 바로 하고 앞 봐."]), ans)
        (holdout if i >= len(IN_SESSION) - 4 else train).append(item)

    emit(train, BENCH / "prompts_v4_train.jsonl", BENCH / "answers_v4_train.jsonl")
    emit(holdout, BENCH / "prompts_v4_holdout.jsonl", BENCH / "answers_v4_holdout.jsonl")

    import collections
    for name, items in (("train", train), ("holdout", holdout)):
        c = collections.Counter(j for _, j, _, _, _ in items)
        print(f"v4 {name}: {len(items)}턴")
        for k, v in sorted(c.items()):
            print(f"   {k:22} {v}")
    print()
    print("기존 v3 데이터(102턴)와 합쳐 학습한다 — 페르소나·반말·쉼표형이 거기서 나온다.")


if __name__ == "__main__":
    build()
