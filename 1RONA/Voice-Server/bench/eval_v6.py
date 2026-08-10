"""v6 평가 — 오늘 실서비스에서 실패한 여섯 유형 + 출력 스타일(=TTS 안정성).

## 왜 별도 평가인가

기존 홀드아웃은 졸음 개입 위주라 v6 가 고치려는 것(호명·되묻기·에코·지시수행·
유도질문·쉼터안내)을 못 잰다. 여기서는 `make_reallog_v6_eval.py` 가 만든,
**오늘 사람이 실제로 한 말**을 그대로 쓴다.

## 스타일도 같이 잰다

2026-08-09 실측에서 GPT-SoVITS 는 **10자 미만 입력의 17% 가 무음**이다.
v5.7 은 학습 데이터가 16.7자인데 출력이 9.0자로 줄어 그 구간에 들어갔다.
그래서 `길이 10자 미만 비율` 은 표현 지표가 아니라 **무음률 예측치**다.

## 채점

정답 문자열을 못 박을 수 없어서(여러 답이 맞다) 그룹별 금지/필수 패턴으로 잰다.
에코는 패턴이 아니라 "입력을 그대로 되돌렸는가"를 직접 본다.

## 사용

    python bench/eval_v6.py --model models/kanana-lora-v57-merged --tag v57
    python bench/eval_v6.py --model models/kanana-lora-v6-merged  --tag v6
    python bench/eval_v6.py --compare bench/out_reallog_v57.json bench/out_reallog_v6.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
BENCH = ROOT / "bench"

PERSONA = ROOT / "server" / "personas" / "daughter.txt"


def load_llm(model_dir: Path):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    import server.llm_service as llm

    cfg = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
    trust = "auto_map" in cfg
    llm._tokenizer = AutoTokenizer.from_pretrained(str(model_dir), trust_remote_code=trust)
    llm._model = AutoModelForCausalLM.from_pretrained(
        str(model_dir), device_map="cuda", trust_remote_code=trust, torch_dtype=torch.bfloat16)
    return llm


def norm(s: str) -> str:
    return re.sub(r"[\s!?.,~]", "", s)


def score(text: str, group: str, rubric: dict, echo_src: str, need_any=()) -> tuple:
    """(통과 여부, 사유 목록)."""
    bad = []
    r = rubric[group]
    # 부정문은 금지어로 치지 않는다 — "차에서 쉬면 안 돼" 는 맞는 답인데
    # '차에서 쉬' 로 걸린다 (2026-08-09 실제 오탐).
    negated = any(w in text for w in ("안 돼", "안돼", "말고", "하면 안", "은 위험", "는 위험"))
    for w in r["bad"]:
        if w in text and not (negated and w in ("차에서 쉬", "갓길에 세우", "갓길에서 쉬")):
            bad.append(f"금지 {w!r}")
    if r["need"] and not any(w in text for w in r["need"]):
        bad.append(f"필수 누락 {r['need']}")
    # 항목별 규칙 — 그룹 공통 규칙만으로는 오탐이 나는 경우에 쓴다.
    # 예: "너 당근 좋아한다며" 에 "당근 싫어!" 는 부정어가 없어도 맞는 답이다.
    if need_any and not any(w in text for w in need_any):
        bad.append(f"정정 누락 {need_any}")

    # 에코 — 입력을 그대로 되돌리면 실패. 부호·공백을 지우고 비교한다
    ns, nt = norm(echo_src), norm(text)
    if ns and (nt == ns or (len(ns) >= 2 and nt.startswith(ns) and len(nt) <= len(ns) + 3)):
        bad.append(f"입력 복창 {echo_src!r}")

    # 공통 — 프로덕션 규칙
    if len(text) > 40:
        bad.append(f"40자 초과({len(text)})")
    if any(w in text for w in ("습니다", "십시오", "하세요", "해요")):
        bad.append("존댓말")
    if not text.strip():
        bad.append("빈 응답")
    return (not bad), bad


def run(model_dir: Path, tag: str, samples: int) -> dict:
    from server import session_manager
    import server.llm_service as llm_mod

    # ⚠ 서빙 페르소나로 못 박는다. config 기본값은 default.txt 라 그냥 두면
    # **다른 페르소나로 평가**하게 된다 — v5.1 때 이 불일치로 회복 재경고가
    # 16% 대 33% 로 갈렸다. .env 를 안 읽는 실행 경로라 여기서 직접 넣는다.
    llm_mod.PERSONA_SYSTEM_PROMPT = PERSONA.read_text(encoding="utf-8").strip()
    llm = load_llm(model_dir)

    prompts = [json.loads(l) for l in
               (BENCH / "prompts_reallog_v6.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    conf = json.loads((BENCH / "rubric_reallog_v6.json").read_text(encoding="utf-8"))
    rubric, meta = conf["rubric"], {m["id"]: m for m in conf["meta"]}

    rows = []
    for p in prompts:
        for k in range(samples):
            sid = f"eval6|{tag}|{p['id']}|{k}"
            session_manager.create_session(sid)
            # 2턴 항목은 1턴 응답을 **고정**해서 히스토리에 심는다 — 되묻기 평가가
            # 1턴 출력에 따라 흔들리면 안 된다.
            for t in p["turns"][:-1]:
                session_manager.append_turn(sid, "user", t["text"])
                session_manager.append_turn(sid, "assistant", t["assistant"])
            last = p["turns"][-1]
            out = list(llm.generate_stream(sid, last["text"], context=last.get("context")))
            session_manager.reset_history(sid)
            text = " ".join(s.strip() for s in out).strip()
            m = meta[p["id"]]
            ok, bad = score(text, p["judge"], rubric, m["echo_src"], m.get("need_any", []))
            rows.append({"id": p["id"], "group": p["judge"], "sample": k,
                         "user": last["text"], "text": text, "pass": ok, "fail": bad})

    by = defaultdict(lambda: [0, 0])
    for r in rows:
        by[r["group"]][1] += 1
        by[r["group"]][0] += r["pass"]
    lens = [len(r["text"]) for r in rows if r["text"]]
    style = {
        "avg_len": sum(lens) / max(1, len(lens)),
        "under10": sum(1 for x in lens if x < 10) / max(1, len(lens)),
        "excl": sum(1 for r in rows if r["text"].endswith("!")) / max(1, len(rows)),
        "starts_eung": sum(1 for r in rows if r["text"].startswith("응")) / max(1, len(rows)),
    }
    res = {"tag": tag, "model_dir": str(model_dir), "samples": samples,
           "total": [sum(v[0] for v in by.values()), sum(v[1] for v in by.values())],
           "by_group": dict(sorted(by.items())), "style": style, "rows": rows}
    out = BENCH / f"out_reallog_{tag}.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[{tag}]  {model_dir.name}")
    print(f"  {'그룹':14}{'통과':>10}")
    for g, (ok, n) in res["by_group"].items():
        print(f"    {g:12}{ok:>4}/{n} {ok/n*100:>4.0f}%")
    ok, n = res["total"]
    print(f"    {'합계':12}{ok:>4}/{n} {ok/n*100:>4.0f}%")
    print(f"\n  스타일 (= TTS 무음 위험)")
    print(f"    평균 길이      {style['avg_len']:.1f}자")
    print(f"    10자 미만      {style['under10']*100:.0f}%   ← 이 구간이 17% 확률로 무음")
    print(f"    느낌표         {style['excl']*100:.0f}%")
    print(f"    '응' 시작      {style['starts_eung']*100:.0f}%")
    print(f"\n  기록 {out}")
    return res


def compare(a: Path, b: Path) -> None:
    A, B = (json.loads(p.read_text(encoding="utf-8")) for p in (a, b))
    print(f"{'그룹':16}{A['tag']:>12}{B['tag']:>12}{'변화':>10}")
    for g in sorted(set(A["by_group"]) | set(B["by_group"])):
        ao, an = A["by_group"].get(g, [0, 0])
        bo, bn = B["by_group"].get(g, [0, 0])
        pa, pb = ao / max(1, an) * 100, bo / max(1, bn) * 100
        print(f"  {g:14}{ao:>3}/{an} {pa:>3.0f}%{bo:>5}/{bn} {pb:>3.0f}%{pb-pa:>+9.0f}p")
    ao, an = A["total"]; bo, bn = B["total"]
    print(f"  {'합계':14}{ao:>3}/{an} {ao/an*100:>3.0f}%{bo:>5}/{bn} {bo/bn*100:>3.0f}%"
          f"{bo/bn*100-ao/an*100:>+9.0f}p")
    print(f"\n{'스타일':16}{A['tag']:>12}{B['tag']:>12}")
    for k, lab, pct in (("avg_len", "평균 길이", False), ("under10", "10자 미만", True),
                        ("excl", "느낌표", True), ("starts_eung", "'응' 시작", True)):
        f = (lambda v: f"{v*100:.0f}%") if pct else (lambda v: f"{v:.1f}자")
        print(f"  {lab:14}{f(A['style'][k]):>12}{f(B['style'][k]):>12}")
    print("\n실패 사례 (뒤 모델):")
    for r in B["rows"]:
        if not r["pass"]:
            print(f"  [{r['group']:11}] {r['user']:22} → {r['text']:28} {r['fail']}")


def main() -> int:
    ap = argparse.ArgumentParser(description="v6 실사용 실패 유형 평가")
    ap.add_argument("--model")
    ap.add_argument("--tag")
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    args = ap.parse_args()
    if args.compare:
        compare(Path(args.compare[0]), Path(args.compare[1]))
        return 0
    if not (args.model and args.tag):
        ap.error("--model 과 --tag 가 필요합니다 (또는 --compare)")
    run(Path(args.model), args.tag, args.samples)
    return 0


if __name__ == "__main__":
    sys.exit(main())
