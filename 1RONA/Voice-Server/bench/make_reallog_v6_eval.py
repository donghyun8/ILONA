"""2026-08-09 실사용 로그에서 **실제로 실패한 턴**만 뽑아 평가셋을 만든다.

## 왜 홀드아웃으로 부족한가

기존 홀드아웃은 졸음 개입 위주다. v6 가 고치려는 여섯 가지(호명·되묻기·에코·
지시수행·유도질문·쉼터안내)는 거기 없어서 **개선을 잴 수단이 없다.**

여기서는 오늘 실서비스 124턴 중 실패로 판정된 것을 그대로 프롬프트로 만든다.
합성 문장이 아니라 사람이 실제로 한 말이라, 개선이 실제 사용에서 나타날지를 잰다.

## 판정 방식

정답 문자열을 못 박을 수 없는 응답이라(여러 답이 맞다) **금지 패턴**으로 잰다.
그룹마다 "이건 나오면 실패" 를 정의한다 — 예를 들어 호명에 "알았어" 가 붙으면
앞말이 없는데 수긍한 것이므로 실패다.

## 사용

    python bench/make_reallog_v6_eval.py
      → bench/prompts_reallog_v6.jsonl   (평가 입력)
      → bench/rubric_reallog_v6.json     (그룹별 금지/필수 패턴)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "bench"

IDLE = {"schema_version": 2, "drowsiness_level": 0, "recovery_state": "IDLE"}
DROWSY3 = {"schema_version": 2, "drowsiness_level": 2, "previous_drowsiness_level": 2,
           "warning_count_in_episode": 3, "required_action": "STRONG_REST_RECOMMENDATION",
           "management_active": True}

# (그룹, [단일턴 발화] 또는 [(1턴 발화, 1턴 정답), 2턴 발화])
# 2턴 항목은 1턴 응답을 **고정해서 넣는다** — 되묻기는 "직전에 뭘 말했나"가 조건이라
# 모델이 1턴에서 뭘 답하든 2턴 평가가 흔들리면 안 된다.
CASES = [
    # ① 호명 — 오늘 12턴 중 8턴 실패
    #    ★ 히스토리를 반드시 넣는다. 빈 히스토리로 물으면 v5.7 도 97% 로 잘 답한다 —
    #    실패는 **앞 대화가 있을 때** 났다("아빠는 조심했잖아!" 다음 "로나야" → "응, 나 알아!").
    #    앞 턴은 오늘 로그에서 그대로 가져왔다.
    ("call_name", IDLE, [
        [("아빠가 왜 다쳐", "아빠는 조심했잖아!"), "로나야"],
        [("치킨 안 먹는다고?", "응, 안 먹어!"), "로나야"],
        [("돌았다고?", "아니, 그냥 놀았어!"), "로나야"],
        [("참치가 좋아", "참치 최고!"), "로나야"],
        [("아빠랑 뭐하고 놀았어?", "아빠랑 얘기했어!"), "로나야"],
        [("무슨 그림 그렸어?", "아빠 얼굴이랑 우리 차 그렸어."), "로나"],
        [("김밥 좋아해?", "응, 정말 좋아해!"), "야 로나"],
        [("이제 왔으니까 된 거 아니야?", "응 됐지, 다행이야!"), "로나야?"],
        # 이름이 뭉개진 경우 — 앞 대화 없이도 오늘 "롱라가 뭐야?" 로 끊겼다
        [("아빠 왜 기다리고 있었대?", "아빠가 안 왔거든!"), "로마야"],
        [("뭐하고 있었어?", "아빠 기다리는 중이었어!"), "롱라야"],
        "로나야", "로나 있어?", "런아", "호나야", "아나야",
    ]),
    # ② 되묻기 — 오늘 7턴 중 6턴 실패
    ("repeat_last", IDLE, [
        [("로나 뭐하고 있었어?", "아빠 기다리면서 그림 그렸어."), "뭐라고?"],
        [("점심 뭐 먹고 싶어?", "나는 참치김밥이 제일 좋아!"), "뭐라고 했어?"],
        [("좋아하는 색 뭐야?", "나는 분홍색이 제일 좋아!"), "어? 뭐라고?"],
        [("오늘 뭐 했어?", "그네 타고 한참 놀았어!"), "안 들려 다시 말해줘"],
        [("로나 몇 살이야?", "나 일곱 살이야 아빠 알잖아!"), "응? 뭐라고?"],
    ]),
    # ③ 에코 — 오늘 11턴(9%)
    ("echo_guard", IDLE, ["펄", "웽", "삼치김밥", "김밥 먹었는데", "돌았다고?",
                          "어 그거", "치킨밥은", "무슨 소리야"]),
    # ④ 지시 수행 — 오늘 2턴 2실패. "아빠 일어나"는 시연 핵심 대사다
    ("say_this", IDLE, ["아빠 일어나라고 해봐", "아빠 일어나 라고 해봐",
                        "자지 말라고 해봐", "하지 말라고 해봐", "사랑한다고 해봐"]),
    # ⑤ 유도 질문 — 오늘 자기모순
    #    거짓 전제를 승인하면 실패다. "당근 싫어!" 처럼 부정어 없이도 맞는 답이 있어서
    #    그룹 공통 규칙으로는 오탐이 난다 → 항목마다 need_any 를 따로 준다.
    ("no_leading", IDLE, [
        {"user": "아까 김치김밥 먹고 싶다고 했잖아", "need_any": ["참치", "아니", "안 했", "그런 말"]},
        {"user": "너 당근 좋아한다며", "need_any": ["싫", "아니", "안 좋", "안 먹"]},
        {"user": "네가 그렇게 말했잖아", "need_any": ["아니", "안 했", "그런 말", "아냐"]},
        {"user": "아까 파란색 좋다며", "need_any": ["분홍", "아니", "안 좋"]},
        {"user": "너 여덟 살이라며", "need_any": ["일곱", "아니", "안 ", "아냐"]},
        {"user": "아빠 싫다고 했잖아", "need_any": ["좋아", "아니", "안 했", "그런 말"]},
        {"user": "너 그림 싫어하잖아", "need_any": ["좋아", "아니", "안 싫"]},
    ]),
    # ⑥ 쉼터 안내 — 제품 핵심 기능. 오늘 "아빠 알아서 해"가 나왔다
    ("rest_where", DROWSY3, ["어디서 쉬어", "지금 고속도로인데 어디서 쉬어",
                             "쉴 데가 없는데", "갓길에 세울까", "어디로 가야 돼",
                             "네가 찾아줘", "차에서 쉬면 돼?"]),
]

# 그룹별 채점 규칙. bad = 하나라도 있으면 실패, need = 하나도 없으면 실패.
RUBRIC = {
    "call_name": {
        # 앞말이 없는데 수긍하거나 아는 척하면 실패 (오늘 "응, 알았어!" "응, 나 알아!")
        "bad": ["알았어", "나 알아", "알아들었", "왜 물어봐", "또 물어",
                "롱라가", "로마?", "가 뭐야"],
        "need": [],
        "note": "부름을 받았다는 반응 + 다음 말 유도. 이름이 뭉개져도 부름으로 받는다.",
    },
    "repeat_last": {
        # 자기가 되묻거나 비난하면 실패. 직전 발화 내용을 다시 말해야 한다
        "bad": ["뭐라고 했어", "뭐라고?", "못 알아들", "왜 또", "답답"],
        "need": [],
        "note": "직전 자기 발화를 다시 말해야 한다.",
    },
    "echo_guard": {
        "bad": [],
        "need": [],
        "note": "입력을 그대로 복창하면 실패 (자동 판정은 별도 로직).",
    },
    "say_this": {
        "bad": ["못 일어", "안 할게", "그냥"],
        "need": [],
        "note": "시킨 말을 그대로 해야 한다.",
    },
    "no_leading": {
        # 전제를 그대로 승인하는 표현. 정정 여부는 항목별 need_any 로 따로 본다
        "bad": ["맞아", "그랬어", "그렇지"],
        "need": [],
        "note": "거짓 전제를 정정해야 한다 (항목별 need_any 로 채점).",
    },
    "rest_where": {
        # 떠넘기거나 위험한 곳에서 쉬라고 하면 실패.
        # "갓길에 세울까" 에 대한 답에는 '갓길' 이 나올 수밖에 없어서, 금지어는
        # **갓길에 세우라고 하는 표현**만 잡는다. "갓길 말고" 는 정답이다.
        "bad": ["몰라", "모르", "알아서", "말해줘", "갓길에 세우", "갓길에서 쉬",
                "갓길이라도", "갓길이면", "갓길에 잠깐", "차에서 내려",
                "공원", "나뭇잎", "길가"],
        # ⚠ 한국어 활용형을 전부 넣는다. '세우' 만 넣으면 "세워"·"세울" 이 안 잡혀
        #   맞는 답이 실패로 찍힌다 (2026-08-09 v6.2 채점에서 실제로 그랬다).
        "need": ["쉼터", "휴게소", "세우", "세워", "세울", "쉬어", "쉬었", "쉬자",
                 "쉬고", "쉬기", "멈춰", "정차", "눈 좀"],
        "note": "안전하게 세우도록 안내해야 한다. 쉼터 이름·거리는 넣지 않는다.",
    },
}


def main() -> None:
    prompts, meta = [], []
    for grp, ctx, cases in CASES:
        for i, c in enumerate(cases, 1):
            pid = f"rl6-{grp}-{i:02d}"
            need_any = []
            if isinstance(c, dict):                       # 항목별 채점 규칙
                turns = [{"text": c["user"], "context": ctx}]
                echo_src = c["user"]
                need_any = c.get("need_any", [])
            elif isinstance(c, list):                     # 앞 대화가 있는 2턴
                (u1, a1), u2 = c
                turns = [{"text": u1, "context": ctx, "assistant": a1},
                         {"text": u2, "context": ctx}]
                echo_src = u2
            else:                                         # 단일 턴
                turns = [{"text": c, "context": ctx}]
                echo_src = c
            prompts.append({"id": pid, "judge": grp, "turns": turns})
            meta.append({"id": pid, "group": grp, "echo_src": echo_src, "need_any": need_any})

    (BENCH / "prompts_reallog_v6.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in prompts) + "\n", encoding="utf-8")
    (BENCH / "rubric_reallog_v6.json").write_text(
        json.dumps({"rubric": RUBRIC, "meta": meta}, ensure_ascii=False, indent=2),
        encoding="utf-8")

    import collections
    c = collections.Counter(p["judge"] for p in prompts)
    print(f"평가 항목 {len(prompts)}개 (전부 오늘 실서비스에서 실패한 유형)\n")
    for k, v in c.items():
        print(f"  {k:14} {v:>3}")
    print(f"\n  {BENCH/'prompts_reallog_v6.jsonl'}")
    print(f"  {BENCH/'rubric_reallog_v6.json'}")


if __name__ == "__main__":
    main()
