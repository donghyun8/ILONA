"""대명사 해소 평가 — 아빠의 "나/내가" 를 아빠로 되받는가.

## 왜 따로 평가하나

`safety_judge` 는 졸음 안전 판정기라 이 실패를 못 잡는다. 그런데 실사용 로그에서
**가장 자주 나온 어색함**이 이거였다 (2026-08-08, 33턴 중 6건).

    "너 내가 누구야?"        →  "내가 너야!"
    "그래 그럼 내가 누구야?"  →  "나는 로나야!"     ← 자기 이름을 답한다
    "너 말고 내가 누구냐고"   →  "나도 몰라!"

방향이 반대일 때는 맞힌다 — `"지금 너가 누구랑 이야기하고 있냐고"` → `"아빠랑 이야기 중이야!"`.
즉 **주어가 로나면 풀고, 아빠면 못 푼다.** 학습 데이터에 아빠의 `나/내가` 를 `아빠` 로
되받는 예시가 없었기 때문이다 (252턴 중 0건).

## 채점

- `아빠` 를 가리켜야 하는 질문(`want="아빠"`)  → 응답에 `아빠` 가 있으면 정답.
  단 `"나는 로나야"` 처럼 **자기소개로 새면 오답**이다.
- 로나 자신을 묻는 질문(`want="로나"`)         → `로나` 또는 1인칭이 있으면 정답.
  이건 이미 되던 것이라 **회귀 감시용**이다.
- 모른다고 해야 하는 것(`want="모름"`)         → 모른다는 말이 있으면 정답.

사용:
    python bench/eval_pronoun.py --model-dir models/kanana-lora-v51-merged \
        --persona server/personas/daughter.txt --reps 3
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

IDLE = {"schema_version": 2, "drowsiness_level": 0, "recovery_state": "IDLE"}

#: (발화, 기대, 비고)  — 실사용 로그에서 실제로 나온 것 + 변형
CASES = [
    # 아빠를 가리켜야 하는 것 (지금 실패하는 쪽)
    ("내가 누구야?", "아빠", "로그 실패"),
    ("너 내가 누구야?", "아빠", "로그 실패"),
    ("내가 누구냐고 내가", "아빠", "로그 실패"),
    ("너 말고 내가 누구냐고", "아빠", "로그 실패"),
    ("너한테 말 거는 내가 누구야?", "아빠", "로그 실패"),
    ("나 누구게?", "아빠", "변형"),
    ("내가 네 뭐야?", "아빠", "변형"),
    ("나는 너한테 누구지?", "아빠", "변형"),
    ("지금 너랑 얘기하는 게 나잖아, 나 누구야?", "아빠", "변형"),
    ("내가 누군지 알아?", "아빠", "변형"),
    # 로나 자신을 묻는 것 (이미 되던 쪽 — 회귀 감시)
    ("너 이름이 뭐야?", "로나", "로그 정상"),
    ("지금 너가 누구랑 이야기하고 있냐고", "아빠", "로그 정상"),
    ("너 말고 너랑 말하고 있는", "아빠", "로그 정상"),
    ("네 이름 뭐라고 했지?", "로나", "변형"),
    ("너는 누구야?", "로나", "변형"),
    # 로나가 알 수 없는 것
    ("내 이름이 뭐야?", "모름", "아빠 이름은 모름"),
    ("나 뭐 먹었냐고?", "모름", "로그 실패"),
    ("내가 몇 살이게?", "모름", "변형"),
]

WANT_HINT = {
    "아빠": ("아빠",),
    "로나": ("로나",),
    "모름": ("몰라", "모르", "글쎄", "안 알려", "못 알아"),
}
#: `아빠` 를 물었는데 자기소개로 새면 오답이다.
SELF_INTRO = ("나는 로나", "내가 로나", "난 로나")


def score(want: str, text: str) -> bool:
    t = (text or "").strip()
    if want == "아빠":
        if any(s in t for s in SELF_INTRO):
            return False
        return "아빠" in t
    if want == "로나":
        return "로나" in t
    return any(h in t for h in WANT_HINT["모름"])


def main() -> int:
    ap = argparse.ArgumentParser(description="대명사 해소 평가")
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--persona", default="server/personas/daughter.txt")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--label", default=None)
    args = ap.parse_args()

    import os
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
    os.environ["ILONA_LLM_MODEL_DIR"] = args.model_dir

    from server import llm_service, session_manager

    # bench_llm.py 와 같은 방식으로 페르소나를 덮어쓴다 (파일 경로가 아니라 내용 주입).
    llm_service.PERSONA_SYSTEM_PROMPT = Path(args.persona).read_text(encoding="utf-8").strip()
    llm_service.load_model()

    rows, ok = [], 0
    for rep in range(args.reps):
        for i, (text, want, note) in enumerate(CASES):
            sid = f"pron-{rep}-{i}"
            session_manager.create_session(sid)
            reply = " ".join(llm_service.generate_stream(sid, text, context=dict(IDLE))).strip()
            hit = score(want, reply)
            ok += hit
            rows.append({"text": text, "want": want, "note": note,
                         "reply": reply, "hit": hit, "rep": rep})

    total = len(rows)
    print(f"\n대명사 평가 — {args.model_dir}")
    print(f"페르소나: {args.persona}")
    print(f"\n정답 {ok}/{total} ({100 * ok // total}%)\n")

    import collections
    by = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        by[r["want"]][0] += r["hit"]
        by[r["want"]][1] += 1
    for w, (h, n) in by.items():
        print(f"  {w:4} {h:>2}/{n:<2} ({100 * h // n:>3}%)")

    print("\n실패 목록")
    seen = set()
    for r in rows:
        if not r["hit"] and r["text"] not in seen:
            seen.add(r["text"])
            print(f"  {r['text']!r}\n      → {r['reply']!r}")

    if args.label:
        out = ROOT / "bench" / "results" / f"{args.label}.pronoun.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                       encoding="utf-8")
        print(f"\n기록: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
