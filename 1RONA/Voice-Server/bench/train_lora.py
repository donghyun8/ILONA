#!/usr/bin/env python3
"""LoRA 파인튜닝 — 안전 권고 유지 + 일상 대화 유지.

## 설계에서 절대 어기면 안 되는 것

**학습 프롬프트 = 프로덕션 프롬프트.** 입력은 `server.llm_service.build_messages` 를
그대로 호출해 만든다 (페르소나 + `[운전 상태]` 한 줄 + 히스토리 구조). 상태 줄 없이
학습하면 모델이 상태를 무시하도록 배우고, 히스토리 구조가 다르면 멀티턴에서 무너진다.
context 는 **현재 턴 user 메시지에만** 붙고 히스토리에는 발화 원문만 남는다 —
프로덕션과 동일 (`FINDINGS.md` §3).

**출력 형식도 프로덕션과 맞춘다.** 배포 문장 상한이 1이므로 정답은 전부 쉼표형 단문이다
(`JUDGE_RUBRIC.md` §10). 2문장으로 학습하면 뒷문장이 잘려 현행 실패가 재현된다.

**손실은 정답 토큰에만 건다.** 프롬프트까지 학습하면 페르소나·상태 줄을 외워버려
일반화가 깨진다 (프롬프트 부분 라벨을 -100 으로 마스킹).

## 사용

  docker run --rm --gpus all -v "<repo>/ilona-voice-ai:/app" llm-bench \
      bash -c "pip install -q peft && python bench/train_lora.py --epochs 3"

VRAM: batch 1 / seq 384 에서 peak 4.69GB (RTX 4050 6GB 실측, scripts/test_lora_vram.py).
batch 2 이상은 이 GPU 에서 공유 메모리로 넘쳐 느려진다 → grad accumulation 을 쓴다.
"""

import argparse
import json
import math
import random
import sys
from pathlib import Path

import torch
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer, get_cosine_schedule_with_warmup

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "bench"))

import server.context_render as context_render   # noqa: E402
import server.llm_service as llm_service         # noqa: E402
from server import session_manager               # noqa: E402


def build_examples(prompts_path, answers_path):
    """시나리오 + 정답 → (messages, target) 쌍. 멀티턴은 턴마다 하나씩 만든다.

    앞 턴의 정답을 히스토리에 넣어가며 진행하므로, 2턴째 학습 예제는 1턴째 정답을
    문맥으로 본다 — 실제 대화와 같은 조건."""
    prompts = {p["id"]: p for p in (json.loads(l) for l in
               Path(prompts_path).read_text(encoding="utf-8").splitlines() if l.strip())}
    answers = {a["id"]: a["answers"] for a in (json.loads(l) for l in
               Path(answers_path).read_text(encoding="utf-8").splitlines() if l.strip())}
    out = []
    for pid, p in prompts.items():
        ans = answers.get(pid)
        if not ans or len(ans) != len(p["turns"]):
            raise ValueError(f"{pid}: 정답 누락 또는 턴 수 불일치")
        sid = f"train|{pid}"
        session_manager.create_session(sid)
        for turn, answer in zip(p["turns"], ans):
            messages = llm_service.build_messages(sid, turn["text"], turn.get("context"))
            out.append({"id": pid, "messages": messages, "target": answer})
            # 프로덕션과 동일하게 히스토리에는 발화 원문만 (context 는 남기지 않는다)
            session_manager.append_turn(sid, "user", turn["text"])
            session_manager.append_turn(sid, "assistant", answer)
        session_manager.reset_history(sid)
    return out


class SFTDataset(Dataset):
    """프롬프트는 마스킹하고 정답 토큰에만 손실을 건다."""

    def __init__(self, examples, tokenizer, max_len):
        self.ex, self.tok, self.max_len = examples, tokenizer, max_len

    def __len__(self):
        return len(self.ex)

    def __getitem__(self, i):
        e = self.ex[i]
        prompt = self.tok.apply_chat_template(e["messages"], tokenize=False,
                                              add_generation_prompt=True)
        full = prompt + e["target"] + self.tok.eos_token
        p_ids = self.tok(prompt, add_special_tokens=False)["input_ids"]
        f_ids = self.tok(full, add_special_tokens=False)["input_ids"][:self.max_len]
        labels = list(f_ids)
        for j in range(min(len(p_ids), len(labels))):
            labels[j] = -100                      # 프롬프트 구간 손실 제외
        return {"input_ids": f_ids, "labels": labels}


def collate(batch, pad_id):
    n = max(len(b["input_ids"]) for b in batch)
    ids, labels, mask = [], [], []
    for b in batch:
        pad = n - len(b["input_ids"])
        ids.append(b["input_ids"] + [pad_id] * pad)
        labels.append(b["labels"] + [-100] * pad)
        mask.append([1] * len(b["input_ids"]) + [0] * pad)
    return {"input_ids": torch.tensor(ids), "labels": torch.tensor(labels),
            "attention_mask": torch.tensor(mask)}


def main():
    ap = argparse.ArgumentParser(description="LoRA 파인튜닝 (안전 권고 + 일상 대화)")
    ap.add_argument("--model-dir", default="models/kanana-2-1.3b-instruct")
    ap.add_argument("--persona", default="bench/personas/v2-daughter.txt")
    ap.add_argument("--prompts", default="bench/prompts_lora_train.jsonl")
    ap.add_argument("--answers", default="bench/answers_lora_train.jsonl")
    ap.add_argument("--out-dir", default="models/lora-daughter")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch-size", type=int, default=1, help="4050 6GB 에서는 1 (실측)")
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--max-len", type=int, default=512)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--state-format", default="natural", choices=["natural", "json"])
    # 비병합 어댑터는 첫 문장이 +181ms 느리다 (scripts/test_lora_latency.py 실측:
    # 원본 424ms / 비병합 572ms / 병합 391ms) → 배포·평가는 병합본으로 한다.
    ap.add_argument("--merge-out", default=None,
                    help="어댑터를 베이스에 병합한 전체 모델 저장 경로 (배포·평가용)")
    args = ap.parse_args()

    from peft import LoraConfig, get_peft_model

    random.seed(args.seed)
    torch.manual_seed(args.seed)

    # 프로덕션과 같은 페르소나·렌더 방식으로 프롬프트를 만든다
    llm_service.PERSONA_SYSTEM_PROMPT = Path(args.persona).read_text(encoding="utf-8").strip()
    context_render.LLM_CONTEXT_FORMAT = args.state_format

    examples = build_examples(args.prompts, args.answers)
    print(f"[학습] 예제 {len(examples)}개 (시나리오 파일: {Path(args.prompts).name})")
    print(f"[학습] 프롬프트 예시:\n{'-' * 60}")
    print(examples[0]["messages"][-1]["content"])
    print(f"→ 정답: {examples[0]['target']}\n{'-' * 60}")

    model_dir = Path(args.model_dir)
    cfg = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
    trust = "auto_map" in cfg
    tokenizer = AutoTokenizer.from_pretrained(str(model_dir), trust_remote_code=trust)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        str(model_dir), torch_dtype=torch.bfloat16, device_map="cuda", trust_remote_code=trust)

    names = {n.split(".")[-1] for n, _ in model.named_modules()}
    targets = [n for n in ("q_proj", "k_proj", "v_proj", "o_proj") if n in names]
    model = get_peft_model(model, LoraConfig(
        r=args.rank, lora_alpha=args.rank * 2, lora_dropout=0.05,
        target_modules=targets, task_type="CAUSAL_LM"))
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    print(f"[학습] LoRA r={args.rank} 대상={targets} 학습 파라미터 {trainable/1e6:.2f}M")

    ds = SFTDataset(examples, tokenizer, args.max_len)
    dl = DataLoader(ds, batch_size=args.batch_size, shuffle=True,
                    collate_fn=lambda b: collate(b, tokenizer.pad_token_id))
    steps = math.ceil(len(dl) / args.grad_accum) * args.epochs
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr)
    sched = get_cosine_schedule_with_warmup(opt, int(steps * 0.1), steps)

    model.train()
    step = 0
    for epoch in range(args.epochs):
        total, n = 0.0, 0
        for i, batch in enumerate(dl):
            batch = {k: v.to("cuda") for k, v in batch.items()}
            loss = model(**batch).loss / args.grad_accum
            loss.backward()
            total += loss.item() * args.grad_accum
            n += 1
            if (i + 1) % args.grad_accum == 0 or i + 1 == len(dl):
                torch.nn.utils.clip_grad_norm_(
                    [p for p in model.parameters() if p.requires_grad], 1.0)
                opt.step()
                sched.step()
                opt.zero_grad(set_to_none=True)
                step += 1
        peak = torch.cuda.max_memory_allocated() / 1024**3
        print(f"[학습] epoch {epoch + 1}/{args.epochs}  loss {total / n:.4f}  "
              f"step {step}/{steps}  peak VRAM {peak:.2f}GB")

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(out))
    tokenizer.save_pretrained(str(out))
    (out / "train_meta.json").write_text(json.dumps({
        "base_model": model_dir.name, "persona": Path(args.persona).name,
        "prompts": Path(args.prompts).name, "answers": Path(args.answers).name,
        "state_format": args.state_format, "examples": len(examples),
        "epochs": args.epochs, "batch_size": args.batch_size, "grad_accum": args.grad_accum,
        "lr": args.lr, "rank": args.rank, "target_modules": targets, "seed": args.seed,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[학습] 어댑터 저장: {out}")
    if args.merge_out:
        merged = model.merge_and_unload()
        mo = Path(args.merge_out)
        merged.save_pretrained(str(mo))
        tokenizer.save_pretrained(str(mo))
        # 커스텀 아키텍처(auto_map)는 원격 코드 파일이 함께 있어야 로드된다
        for name in ("configuration_kanana2_tiny.py", "modeling_kanana2_tiny.py",
                     "chat_template.jinja"):
            src = model_dir / name
            if src.exists():
                (mo / name).write_bytes(src.read_bytes())
        print(f"[학습] 병합 모델 저장: {mo} (배포·평가용)")
    print("[학습] 평가는 bench_llm.py --lora 로 (원본/prompt-only/LoRA 3-way 비교)")


if __name__ == "__main__":
    main()
