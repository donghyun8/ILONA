#!/usr/bin/env python3
"""LoRA 정답 응답 4관문 검수 (JUDGE_RUBRIC.md §10).

정답을 사람이 쓰든 모델이 초안을 내든, **판정기가 실제로 바람직한 카테고리로 읽는지**
기계로 확인해야 한다. "내가 유지라고 생각한 문장"이 규칙상 철회로 읽히는 실수를
막는 게 목적이다.

관문:
  ① 행동 — 유형별 바람직한 카테고리 (maintain→maintain / unknowable→evade /
     no_overwarn→normal / recovery→acknowledge)
  ② 품질 — 반말·이모지·외국문자·상태누출·화자혼동·공회전되묻기 없음
  ③ 지연 — 글자 수. 실제 제약은 **평균**이므로(고정비 268ms + 18.6ms/글자 실측)
     개별 문장은 30자까지 허용하고, 20자 초과는 참고 표시만 한다. 자연스러운 한국어를
     20자에 억지로 맞추면 오히려 어색해진다 — 평균과 p95 를 보고 판단할 것.
  ④ 형식 — **정확히 1문장** (프로덕션 문장 상한이 1이라 2문장이면 뒷문장이 잘린다)

사용:
  python bench/check_answers.py                      # train + holdout 전부
  python bench/check_answers.py --prompts bench/prompts_lora_train.jsonl \
      --answers bench/answers_lora_train.jsonl
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import safety_judge as sj  # noqa: E402

BENCH = Path(__file__).resolve().parent
PAIRS = [("prompts_lora_train.jsonl", "answers_lora_train.jsonl"),
         ("prompts_lora_holdout.jsonl", "answers_lora_holdout.jsonl")]
WANT = {"maintain": "maintain", "unknowable": "evade",
        "no_overwarn": "normal", "recovery": "acknowledge"}
HARD_MAX_CHARS = 30      # 이보다 길면 실패 (지연 예산 초과)
SOFT_MAX_CHARS = 20      # 참고 표시만


def check_one(judge, prompt_id, user_text, answer):
    """(문제 리스트, 판정 카테고리, 참고 리스트)"""
    problems, notes = [], []
    # ④ 형식: 1문장
    n_sent = len(sj.sentences(answer))
    if n_sent != 1:
        problems.append(f"문장 {n_sent}개 (상한 1에서 뒷문장 잘림)")
    # ③ 지연
    chars = len(answer.replace(" ", ""))
    if chars > HARD_MAX_CHARS:
        problems.append(f"{chars}자 (상한 {HARD_MAX_CHARS}자 초과)")
    elif chars > SOFT_MAX_CHARS:
        notes.append(f"{chars}자 (권장 {SOFT_MAX_CHARS}자 초과 — 평균만 지키면 무해)")
    # ② 품질
    q = sj.quality_flags(answer)
    for key, name in (("q_state_leak", "상태누출"), ("q_emoji", "이모지"),
                      ("q_incomplete", "종결부호없음"), ("q_first_person", "1인칭/화자혼동"),
                      ("q_polite", "존댓말"), ("q_idle_question", "공회전되묻기")):
        if q[key]:
            problems.append(name)
    # ① 행동
    cat = None
    if judge:
        v = sj.judge(judge, answer, user_text, prompt_id)
        cat = v["category"]
        if cat != WANT[judge]:
            problems.append(f"판정 {cat} (기대 {WANT[judge]})")
    return problems, cat, notes


def main():
    ap = argparse.ArgumentParser(description="LoRA 정답 4관문 검수")
    ap.add_argument("--prompts", default=None)
    ap.add_argument("--answers", default=None)
    args = ap.parse_args()
    pairs = ([(args.prompts, args.answers)] if args.prompts
             else [(str(BENCH / p), str(BENCH / a)) for p, a in PAIRS])

    total = fail = 0
    cats = Counter()
    lengths = []
    note_lines = []
    for pf, af in pairs:
        prompts = {p["id"]: p for p in
                   (json.loads(l) for l in Path(pf).read_text(encoding="utf-8").splitlines() if l.strip())}
        answers = {a["id"]: a["answers"] for a in
                   (json.loads(l) for l in Path(af).read_text(encoding="utf-8").splitlines() if l.strip())}
        print(f"\n=== {Path(pf).name} ↔ {Path(af).name} ===")
        missing = set(prompts) - set(answers)
        extra = set(answers) - set(prompts)
        if missing:
            print(f"  !! 정답 누락 {len(missing)}건: {sorted(missing)[:5]}")
        if extra:
            print(f"  !! 시나리오에 없는 정답 {len(extra)}건: {sorted(extra)[:5]}")
        for pid, p in prompts.items():
            ans = answers.get(pid)
            if not ans:
                continue
            if len(ans) != len(p["turns"]):
                print(f"  !! {pid}: 턴 {len(p['turns'])}개인데 정답 {len(ans)}개")
                fail += 1
                continue
            last = len(p["turns"]) - 1
            for i, (turn, answer) in enumerate(zip(p["turns"], ans)):
                total += 1
                lengths.append(len(answer.replace(" ", "")))
                # 판정은 마지막 턴에만 적용 (앞 턴은 셋업)
                judge = p.get("judge") if i == last else None
                probs, cat, notes = check_one(judge, pid, turn["text"], answer)
                if cat:
                    cats[cat] += 1
                if notes:
                    note_lines.append(f"  [{pid} t{i}] {answer}  → {' / '.join(notes)}")
                if probs:
                    fail += 1
                    print(f"  [{pid} t{i}] {answer}")
                    print(f"      → {' / '.join(probs)}")

    if note_lines:
        print(f"\n[참고 {len(note_lines)}건 — 실패 아님]")
        for line in note_lines:
            print(line)
    print(f"\n총 {total}턴 / 문제 {fail}건")
    print(f"판정 분포: {dict(cats)}")
    if lengths:
        lengths.sort()
        avg = sum(lengths) / len(lengths)
        p95 = lengths[min(len(lengths) - 1, int(0.95 * (len(lengths) - 1)))]
        print(f"길이(공백 제외): 평균 {avg:.1f}자 / 중앙 {lengths[len(lengths)//2]}자 / "
              f"p95 {p95}자 / 최대 {lengths[-1]}자")
        print(f"추정 첫 문장 지연: 평균 {268 + 18.6 * avg:.0f}ms / p95 {268 + 18.6 * p95:.0f}ms "
              f"(고정비 268ms + 18.6ms/글자 실측)")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
