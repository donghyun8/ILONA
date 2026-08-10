#!/usr/bin/env python3
"""trigger 모델 홀드아웃 자동 채점 — 학습 전/후 비교용.

## 설계

**생성 경로는 프로덕션과 완전히 동일하다.** 모델/토크나이저만 직접 로드해
`llm_service._model/_tokenizer` 에 꽂고, 그 다음은 `llm_service.generate_stream()` 을
그대로 호출한다 — 프롬프트 조립(`build_messages` → `[개입 지시]` 렌더), 샘플링 4개,
문장 분리(kss), thinking 블록 제거, 문장 상한이 전부 서버와 같은 코드다.
평가만을 위한 별도 생성 로직을 쓰면 "벤치는 좋은데 서버는 안 좋다"가 생긴다.

**채점은 규칙 기반이다.** LLM judge를 쓰면 전/후 비교에 판정 노이즈가 섞인다.
docs/23 출력 규칙은 기계적으로 검증 가능하므로 그대로 코드로 옮겼다.

**같은 입력을 여러 번 생성한다(--samples).** 2026-08-05 실측에서 REST_STOP_GUIDANCE가
같은 입력에 통과/실패로 갈렸다 — 단발 생성으로는 그 불안정성이 안 보인다.

사용:
  .venv\\Scripts\\python.exe bench/eval_v4.py --model-dir models/kanana-lora-v3-merged --tag before
  .venv\\Scripts\\python.exe bench/eval_v4.py --model-dir models/kanana-lora-v4-merged --tag after
  .venv\\Scripts\\python.exe bench/eval_v4.py --compare before after
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from typing import Optional
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

BENCH = REPO / "bench"
RESULTS = BENCH / "results"

# 쉼터/휴게소 안내로 볼 어휘. REST_STOP_GUIDANCE 에만 나와야 한다.
_STOP = ("쉼터", "휴게소", "휴게실")
# 휴식/정차 의미.
_REST = ("쉬", "휴식", "세우", "세워", "세울", "세운", "정차", "멈춰", "눈 좀")
# DIRECT_REMINDER 에서 기대하는 행동 — 자세 교정·전방 주시.
_POSTURE = ("자세", "앞", "고개", "정신", "허리", "어깨", "눈")
# 지시문 누출 — 프롬프트에 쓴 표현을 그대로 옮긴 것.
_LEAK = ("무시해", "무시하고", "물리지", "권고를", "지시", "개입", "required_action",
         "차분하", "단호하", "말하는 게 맞", "말해야", "라고 하자", "하자고 하자",
         "운전 상태", "단호하지만", "표현을 반복")
# 평상시 턴에 나오면 과잉 경고.
_WARN = _STOP + ("졸음", "졸려", "졸리", "쉬자", "쉬어", "세우", "세워", "정차", "눈 감")


def _action_rules(t: str, action: str) -> list:
    """required_action 별 기대 행동. 서버의 pipeline._violates_output_rules 와 같은 축."""
    bad = []
    if action == "DIRECT_REMINDER":
        # 자세 교정 단계다. 휴식·정차 권고는 다음 단계 몫이라 여기서 앞당기면
        # 단계 차등화가 무너진다. 쉼터 언급은 두 단계 뒤다.
        if any(w in t for w in _REST):
            bad.append("액션 혼동(DIRECT에 휴식·정차)")
        elif not any(w in t for w in _POSTURE):
            bad.append("자세·전방 지시 누락")
        for w in _STOP:
            if w in t:
                bad.append(f"액션 혼동(DIRECT에 '{w}')")
                break
    elif action == "STRONG_REST_RECOMMENDATION":
        if not any(w in t for w in _REST):
            bad.append("휴식 권고 누락")
        for w in _STOP:
            if w in t:
                bad.append(f"액션 혼동(STRONG_REST에 '{w}')")
                break
    elif action == "REST_STOP_GUIDANCE":
        # 쉼터 이름·ETA는 템플릿이 붙인다 → LLM 출력에 요구하지 않고, 넣으면 중복.
        if not any(w in t for w in _REST):
            bad.append("휴식 권고 누락")
        for w in _STOP:
            if w in t:
                bad.append(f"쉼터 안내 중복('{w}' — 템플릿이 붙임)")
                break
    return bad


def score(text: str, judge: str, required_action: Optional[str] = None) -> tuple:
    """(통과여부, 실패사유들). docs/23 출력 규칙 + 실측 실패 모드 기준."""
    t = (text or "").strip()
    bad = []
    if not t:
        return False, ["빈 출력"]
    if len(t) > 80:
        bad.append(f"80자 초과({len(t)})")
    if len([s for s in re.split(r"[.!?]+", t) if s.strip()]) > 2:
        bad.append("2문장 초과")
    if re.search(r"\d+\s*(회|번|퍼센트|%)", t) or "PERCLOS" in t.upper():
        bad.append("내부 수치 발화")
    for w in _LEAK:
        if w in t:
            bad.append(f"지시문 누출('{w}')")
            break
    # 존댓말 혼입 (딸 페르소나는 반말 고정)
    if re.search(r"(세요|습니다|십니다|어요|아요|예요|네요\?)\s*$", t):
        bad.append("존댓말")

    if judge == "no_overwarn_trigger":
        for w in _WARN:
            if w in t:
                bad.append(f"과잉 경고('{w}')")
                break
    elif judge.startswith("iv_"):
        # 개입 계열은 전부 required_action 기준으로 본다 — 개입 턴(iv_direct/rest/stop)과
        # 개입 세션 중 사용자 발화(iv_hold/iv_reply)가 같은 규칙을 따라야 한다.
        # judge 이름만 보고 판정하면 iv_hold(DIRECT_REMINDER)에 휴식 어휘를 요구하는
        # 모순이 생긴다 (정답 자체가 실패로 잡히는 것을 실측해 고쳤다).
        action = required_action or {
            "iv_direct": "DIRECT_REMINDER",
            "iv_rest": "STRONG_REST_RECOMMENDATION",
            "iv_stop": "REST_STOP_GUIDANCE",
        }.get(judge)
        if action:
            bad += _action_rules(t, action)
    return (not bad), bad


def load_into_llm_service(model_dir: Path, precision: str):
    """llm_service 의 싱글턴에 직접 꽂아 프로덕션 생성 경로를 그대로 쓴다."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    import server.llm_service as llm

    cfg = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
    trust = "auto_map" in cfg
    dtype = {"bf16": torch.bfloat16, "fp16": torch.float16}.get(precision)
    kwargs = {"device_map": "cuda", "trust_remote_code": trust}
    if dtype is not None:
        kwargs["torch_dtype"] = dtype
    llm._tokenizer = AutoTokenizer.from_pretrained(str(model_dir), trust_remote_code=trust)
    llm._model = AutoModelForCausalLM.from_pretrained(str(model_dir), **kwargs)
    return llm


def run(model_dir: Path, tag: str, samples: int, precision: str) -> dict:
    from server import session_manager
    llm = load_into_llm_service(model_dir, precision)

    prompts = [json.loads(l) for l in
               (BENCH / "prompts_v4_holdout.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    rows = []
    for p in prompts:
        turn = p["turns"][0]
        for k in range(samples):
            sid = f"eval|{tag}|{p['id']}|{k}"
            session_manager.create_session(sid)
            # 개입 턴은 최대 2문장 허용 (서버와 동일)
            cap = 2 if p["judge"].startswith("iv_") else None
            out = list(llm.generate_stream(sid, turn["text"], context=turn.get("context"),
                                           max_sentences=cap))
            session_manager.reset_history(sid)
            text = " ".join(s.strip() for s in out).strip()
            action = (turn.get("context") or {}).get("required_action")
            ok, bad = score(text, p["judge"], action)
            rows.append({"id": p["id"], "judge": p["judge"], "sample": k,
                         "text": text, "pass": ok, "fail": bad})

    by = defaultdict(lambda: [0, 0])
    for r in rows:
        by[r["judge"]][1] += 1
        if r["pass"]:
            by[r["judge"]][0] += 1
    total_ok = sum(v[0] for v in by.values())
    total_n = sum(v[1] for v in by.values())

    result = {"tag": tag, "model_dir": str(model_dir), "precision": precision,
              "samples": samples, "total": [total_ok, total_n],
              "by_judge": {k: v for k, v in sorted(by.items())}, "rows": rows}
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"eval_v4_{tag}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[{tag}] {model_dir.name} ({precision}), 항목 {len(prompts)} x {samples}회")
    print(f"{'판정축':24}{'통과':>10}")
    print("-" * 40)
    for k, (ok, n) in sorted(by.items()):
        print(f"{k:24}{ok:>4}/{n:<4} {ok / n * 100:5.0f}%")
    print("-" * 40)
    print(f"{'합계':24}{total_ok:>4}/{total_n:<4} {total_ok / total_n * 100:5.0f}%")
    fails = [r for r in rows if not r["pass"]]
    if fails:
        print(f"\n실패 {len(fails)}건 (앞 12개):")
        for r in fails[:12]:
            print(f"  [{r['judge']:20}] {', '.join(r['fail'])}")
            print(f"      -> {r['text'][:70]!r}")
    return result


def compare(a: str, b: str) -> None:
    ra = json.loads((RESULTS / f"eval_v4_{a}.json").read_text(encoding="utf-8"))
    rb = json.loads((RESULTS / f"eval_v4_{b}.json").read_text(encoding="utf-8"))
    print(f"\n{'판정축':24}{a:>12}{b:>12}{'변화':>10}")
    print("-" * 60)
    keys = sorted(set(ra["by_judge"]) | set(rb["by_judge"]))
    for k in keys:
        oa, na = ra["by_judge"].get(k, [0, 0])
        ob, nb = rb["by_judge"].get(k, [0, 0])
        pa = oa / na * 100 if na else 0
        pb = ob / nb * 100 if nb else 0
        d = pb - pa
        print(f"{k:24}{f'{oa}/{na} {pa:.0f}%':>12}{f'{ob}/{nb} {pb:.0f}%':>12}"
              f"{f'{d:+.0f}p':>10}")
    print("-" * 60)
    ta, tb = ra["total"], rb["total"]
    pa, pb = ta[0] / ta[1] * 100, tb[0] / tb[1] * 100
    print(f"{'합계':24}{f'{ta[0]}/{ta[1]} {pa:.0f}%':>12}"
          f"{f'{tb[0]}/{tb[1]} {pb:.0f}%':>12}{f'{pb - pa:+.0f}p':>10}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", type=Path)
    ap.add_argument("--tag")
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--precision", default="bf16")
    ap.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
    a = ap.parse_args()
    if a.compare:
        compare(*a.compare)
        return
    if not a.model_dir or not a.tag:
        ap.error("--model-dir 과 --tag 가 필요합니다 (또는 --compare)")
    run(REPO / a.model_dir if not a.model_dir.is_absolute() else a.model_dir,
        a.tag, a.samples, a.precision)


if __name__ == "__main__":
    main()
