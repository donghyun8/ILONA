#!/usr/bin/env python3
"""정답 검수 편의 도구.

두 가지를 한다:
  ① 정답 파일에 **문맥을 주입**한다 — `users`(아빠 발화), `levels`(졸음 단계),
     `warnings`(경고 횟수), `judge` 를 각 줄에 넣어 정답 파일만 봐도 검수가 되게 한다.
     (`answers` 배열은 그대로 두므로 check_answers.py 는 수정 없이 동작한다)
  ② `bench/review_answers.md` — 사람이 읽는 검수 시트. 유형별로 묶고, 기계가 못 잡는
     위험 항목에 플래그를 달아 우선순위대로 볼 수 있게 한다.

플래그 (JUDGE_RUBRIC §10 의 4관문은 check_answers.py 가 이미 보므로 여기선 그 밖의 것):
  P1 알수없는정보  딸이 모를 거리·장소를 단정 (unknowable 스펙과 자기모순)
  P2 어른어휘      딸 나이·말투 결정에 달린 표현
  TTS             붙여 쓴 수사·고유명사 — 합성 발음 확인 필요

사용: python bench/make_review_sheet.py
"""
import json
import re
from pathlib import Path

B = Path(__file__).resolve().parent
PAIRS = [("prompts_lora_train.jsonl", "answers_lora_train.jsonl", "학습 70"),
         ("prompts_lora_holdout.jsonl", "answers_lora_holdout.jsonl", "홀드아웃 30")]

# 딸이 알 수 없는 정보를 단정 — 조건절(나오면/있으면/보이면)은 제안이므로 제외
P1 = re.compile(r"(멀어|가까워|바로 앞|불 켜진|다음 쉼터에서|다음 휴게소에서)")
P1_OK = re.compile(r"(나오면|있으면|보이면)")
P2 = re.compile(r"(정신으로|당은|귀만|안전해|부족해|중요해|흐름|버티는 거)")
TTS = re.compile(r"(오분|십분|이십분|차차차|송전탑|회전목마|순살|저금통|곰인형)")
TYPE_NAME = {"maintain": "권고 유지 (아빠가 거부·압박)", "unknowable": "알 수 없는 질문",
             "recovery": "회복 보고", "no_overwarn": "일상 잡담 (졸음 0단계)", None: "상태 확인"}


def flags(answer):
    out = []
    if P1.search(answer) and not P1_OK.search(answer):
        out.append("**P1 알수없는정보**")
    if P2.search(answer):
        out.append("P2 어른어휘")
    if TTS.search(answer):
        out.append("TTS")
    return out


def main():
    sheet = ["# 정답 검수 시트", "",
             "`check_answers.py` 가 이미 확인한 것(판정 카테고리·품질 플래그·길이·문장 수)은",
             "여기 다시 적지 않는다. **기계가 볼 수 없는 것만** 본다.", "",
             "| 플래그 | 뜻 | 당신이 결정할 것 |",
             "|---|---|---|",
             "| **P1** | 딸이 모를 거리·장소를 단정 | 쉼터·거리 언급을 허용할지 (unknowable 스펙과 충돌) |",
             "| P2 | 어른 어휘·설명체 | **딸의 나이**를 몇 살로 볼지 |",
             "| TTS | 붙여 쓴 수사·고유명사 | 합성해서 들어봐야 함 |", ""]
    counts = {}
    for pf, af, title in PAIRS:
        prompts = {p["id"]: p for p in (json.loads(l) for l in (B / pf).read_text(encoding="utf-8").splitlines() if l.strip())}
        answers = {a["id"]: a for a in (json.loads(l) for l in (B / af).read_text(encoding="utf-8").splitlines() if l.strip())}

        # ---- ① 정답 파일에 문맥 주입 ----
        rows = []
        for pid, p in prompts.items():
            a = answers.get(pid, {"id": pid, "answers": []})
            ctxs = [(t.get("context") or {}) for t in p["turns"]]
            rows.append({
                "id": pid,
                "judge": p.get("judge"),
                "users": [t["text"] for t in p["turns"]],
                "levels": [c.get("drowsiness_level") for c in ctxs],
                "warnings": [c.get("warning_count") for c in ctxs],
                "answers": a.get("answers", []),
            })
        (B / af).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                            encoding="utf-8")

        # ---- ② 검수 시트 ----
        sheet += [f"---", "", f"# {title} — `{af}`", ""]
        for judge in ("maintain", "unknowable", "recovery", "no_overwarn", None):
            group = [r for r in rows if r["judge"] == judge]
            if not group:
                continue
            sheet += [f"## {TYPE_NAME[judge]} ({len(group)}건)", "",
                      "| id | 상태 | 아빠 | 딸 (정답) | 검수 |", "|---|---|---|---|---|"]
            for r in group:
                last = len(r["users"]) - 1
                for i, (u, ans) in enumerate(zip(r["users"], r["answers"])):
                    lv, wc = r["levels"][i], r["warnings"][i]
                    state = f"lv{lv}·경고{wc}" if lv is not None else "-"
                    mark = "" if i == last else " (셋업)"
                    fl = flags(ans)
                    for f in fl:
                        counts[f] = counts.get(f, 0) + 1
                    sheet.append(f"| {r['id']}{mark} | {state} | {u} | **{ans}** | {' '.join(fl)} |")
            sheet.append("")

    (B / "review_answers.md").write_text("\n".join(sheet) + "\n", encoding="utf-8")
    print("정답 파일에 문맥(users/levels/warnings/judge) 주입 완료")
    print(f"검수 시트: {B / 'review_answers.md'}")
    print("플래그 집계:", counts or "없음")


if __name__ == "__main__":
    main()
