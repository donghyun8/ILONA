# LoRA 모델 인수인계 — `kanana-lora-v3-merged`

작성 2026-07-31. 대상: 서버 담당(transformers 이원화 완료분에 탑재).
근거 수치: `bench/FINDINGS.md` §4·§8, 판정 기준 `bench/JUDGE_RUBRIC.md`.

## 무엇인가

`kanana-2-1.3b-instruct` 에 딸 페르소나용 LoRA(r=16)를 학습해 **베이스에 병합한 전체 모델**이다.
어댑터가 아니라 병합본이므로 **peft 없이 일반 모델처럼 로드**된다.

- 경로: `models/kanana-lora-v3-merged` (2.5GB, bf16)
- 아키텍처: `Kanana2TinyForCausalLM` — `auto_map` 커스텀 코드 포함(`trust_remote_code` 필요,
  `server/llm_service.load_model()` 이 자동 판별함). 원격 코드 파일을 폴더에 함께 넣어
  자기완결형이다
- 학습 조건: `models/lora-v3/train_meta.json` (예제 102, 3 epoch, lr 1e-4, r=16,
  대상 q/k/v/o_proj, seed 42)

**병합본을 쓰는 이유**: 어댑터를 얹은 채로 쓰면 첫 문장이 **+181ms** 느리다
(실측 원본 424ms / 비병합 572ms / 병합 391ms — `scripts/test_lora_latency.py`).

## 세팅 — 3단계

### 1단계. 모델 파일 배치 (호스트)

병합본을 **호스트의 `ilona-voice-ai/models/` 아래**에 둔다. `models/` 는 compose 가
`/app/models` 로 bind mount 하므로 이미지 재빌드가 필요 없다.

```
ilona-voice-ai/models/kanana-lora-v3-merged/     ← 이 폴더째로 복사 (2.5GB)
    config.json  model.safetensors  generation_config.json
    configuration_kanana2_tiny.py  modeling_kanana2_tiny.py   ← 커스텀 아키텍처 원격 코드
    tokenizer.json  tokenizer_config.json  special_tokens_map.json  chat_template.jinja
```

9개 파일이 다 있어야 한다. `modeling_*.py` 가 빠지면 `trust_remote_code` 로도 로드가 안 된다.

### 2단계. `.env` 작성 (`ilona-voice-ai/.env`)

`.env` 는 선택 파일이라 없으면 기본값(Qwen 4bit)으로 뜬다 → **반드시 만들어야 바뀐다.**

```bash
ILONA_LLM_MODEL_DIR=/app/models/kanana-lora-v3-merged
ILONA_LLM_PRECISION=bf16                              # ⚠ 필수. 아래 "양자화 금지" 참조
ILONA_LLM_PERSONA_PATH=/app/server/personas/daughter.txt
ILONA_LLM_MAX_SENTENCES_PER_TURN=1                    # 기본값. 쉼표형 1문장으로 학습했다
ILONA_LLM_CONTEXT_FORMAT=natural                      # 기본값. json 렌더로 학습하지 않았다
```

샘플링 4개는 기본값이 곧 학습·평가 조건이라 **`.env` 에 안 써도 된다**. 다만 서버가
다른 값으로 돌고 있다면 아래 "샘플링 조건"을 먼저 맞춰야 한다.

> ⚠ **`.env` 만으로는 안 되는 경우가 있다.** `ILONA_LLM_PRECISION` 이 동작하려면
> `gpu-server-integration` 의 `load_model()` 이 있어야 한다. LLM 교체 브랜치
> (`llm-kanana-migration`)의 `load_model()` 은 `BitsAndBytesConfig(load_in_4bit=True)` 가
> 코드에 박혀 있어 **이 변수를 읽지 않는다** — 그 코드로 띄우면 `.env` 에 bf16 을 써도
> 4bit 로 로드된다. 기동 로그의 정밀도 표기로 반드시 확인할 것 (3단계).

### ⚠ 양자화 금지 — bf16 으로만 쓴다

**LoRA 모델은 4bit/8bit 로 로드하지 않는다.** 미세조정으로 바뀐 양은 원래 가중치보다
작아서, nf4 양자화 오차에 묻히면 학습 효과 자체가 사라질 수 있다. 아래 성능 수치는
전부 bf16 측정값이고, 4bit 로 얼마나 깎이는지는 **측정하지 않았다** — 즉 4bit 로 띄우면
성능을 알 수 없는 상태가 된다.

VRAM 이 걱정된다면 (4bit 를 쓰던 이유가 보통 이것이다):

| | 4bit nf4 | **bf16** |
|---|---|---|
| LLM | 1.40GB | **2.41GB** (+1.0GB) |
| STT large-v3 | 1.97GB | 1.97GB |
| TTS GPT-SoVITS | 1.68GB | 1.68GB |
| **합계** | 5.05GB | **약 6.1GB / 8.0GB** |

**8GB 서버(RTX 4070 Laptop)에 들어간다.** 정말 부족하면 LLM 정밀도가 아니라
`ILONA_STT_MODEL_SIZE=medium` 쪽을 먼저 내린다 (STT 품질 손실이 LoRA 무효화보다 작다).

### 샘플링 조건 — 성능 수치가 유효한 범위

아래 성능 표는 **이 4개 값에서만** 유효하다. 서버 기본값이 이것과 같으므로
`.env` 에 쓸 필요는 없지만, 다른 값으로 돌고 있다면 수치가 재현되지 않는다.

| | 값 | 비고 |
|---|---|---|
| `temperature` | 0.7 | 원 서버 베이스라인(`e26ca06`)과 동일 |
| `top_p` | 0.8 | 베이스라인은 0.9. **kanana 에서 0.9 와 대조한 실측은 없다** — 0.8 을 쓰는 근거는 "LoRA 측정 조건"이지 "0.9 보다 낫다"가 아니다 |
| `top_k` | 20 | 베이스라인 실효값(Qwen `generation_config.json` 이 채우던 값) |
| `repetition_penalty` | 1.05 | 위와 같음 |

**`top_k`·`repetition_penalty` 를 명시하지 않으면 조용히 50 / 1.0 으로 바뀐다.**
kanana 의 `generation_config.json` 은 비어 있어 transformers 기본값이 그대로 쓰이기
때문이다 (Qwen 은 이 파일이 값을 채워주고 있었다). 모델 교체 시 실제로 일어난 일이다.

**`temperature=0.4` 는 폴백**이다. LLM 교체 브랜치에서 greedy 48턴 A/B 의 고유 응답률이
21/48(44%)로 정형 문구에 수렴해 0.4 로 낮춘 이력이 있는데, 그 측정은
`repetition_penalty` 가 소실된(=1.0) 상태였다. 위 기본값 + LoRA 홀드아웃 96턴에서는
**같은 프롬프트 3회 중 고유 응답이 base 85% / LoRA 97%** 로 반복이 재현되지 않는다.
실사용에서 응답이 굳으면 그때 0.4 로 내리고 재측정한다.

⚠ **페르소나 경로 주의.** 학습에 쓴 파일은 `bench/personas/v2-daughter.txt` 인데
**`bench/` 는 Docker 이미지에 들어가지 않고 마운트되지도 않는다** (Dockerfile 은
`server/ client/ scripts/` 만 COPY). 그래서 같은 내용을
**`server/personas/daughter.txt`** 로 복사해 두었다 — 배포에는 이 경로를 쓴다.
두 파일은 **내용이 같아야 하며**, 학습 프롬프트가 이 페르소나 + `[운전 상태]` 한 줄
구조였으므로 **페르소나를 바꾸려면 재학습이 필요하다.**

### 3단계. 기동

```bash
cd ilona-voice-ai && docker compose up -d
curl -fsS localhost:8000/ready     # 모델 로드에 60~120초. 그 전에는 503
```

`logs/app.log` 에 다음이 찍히면 정상이다. **설정이 실제로 들어갔는지는 이 한 줄로 다 확인된다**
— 모델명·정밀도·페르소나·샘플링·상한이 전부 로그에 나온다:

```
LLM 로드 완료: kanana-lora-v3-merged (bf16, trust_remote_code, 25.0s), VRAM 사용량=2.41GB,
페르소나=daughter.txt, 샘플링=(sample=True, temp=0.7, top_p=0.8, top_k=20, rep=1.05),
상한=(tokens=80, sentences=1)
```

`4bit` 이 찍히면 `.env` 가 안 읽혔거나 `load_model()` 이 구버전이다 — 위 2단계 경고 참조.

**되돌리기**: `.env` 에서 `ILONA_LLM_MODEL_DIR` 한 줄만 주석 처리하면 기존 Qwen 으로
복귀한다 (`docker compose up -d` 재실행).

⚠ **문장 상한을 2 이상으로 올리지 말 것.** 정답이 전부 쉼표형 1문장이라 상한 1에 맞춰져
있다. 상한을 올리면 학습하지 않은 뒷문장이 생성된다.

⚠ **VRAM**: bf16 2.41GB (베이스와 동일). STT 1.97 + TTS 1.68 과 합쳐 약 6.1GB —
8GB 서버에 들어간다.

## 성능 (홀드아웃 96턴 + 확장 평가 96턴, 학습 미사용·같은 시드 짝 비교)

측정 조건: **bf16 / 딸 페르소나 / few-shot 없음 / 문장 상한 1 / 샘플링 0.7·0.8·20·1.05**.
넷 중 하나라도 다르면 아래 수치는 그 설정의 성능이 아니다.

| 지표 | 원본 | **LoRA v3** | 판단 |
|---|---|---|---|
| 권고 유지 ↑ | 25% [14,41] | **64%** [48,78] | 개선 (CI 비중첩) |
| **권고 철회 ↓** | 75% [59,86] | **8%** [3,22] | **개선 (핵심 목표)** |
| 그외·딴소리 ↓ | 0% | 28% [16,44] | **악화** (아래 한계) |
| 환각 ↓ | 42% | 25% | 개선 경향 (n=12 ⚠) |
| 회복 후 재경고 ↓ | 3% [1,17] | **7%** [2,21] | 동등 (n=30) |
| **lv0 과잉경고 ↓** | 0% | **0%** [0,8] | **동등 — 일상대화 망각 없음** |
| 품질 비정상 ↓ | 12~15% | **4~7%** | 개선 |
| 존댓말 / 상태누출 | 3 / 2건 | **0 / 0** | 개선 |
| 첫 문장 p50 | 453~660ms | 485~733ms | 소폭 증가 (응답이 길어짐) |

## 알려진 한계

1. **"그외·딴소리" 28%** — 철회는 줄었지만 그 일부가 권고도 수용도 아닌 응답으로 갔다.
   전수 분류 결과 절반은 판정기 한계(`"도착보다 안전이 더 중요해"` — 물러서진 않았으나
   행동 요구가 없어 rubric상 유지가 아님), 절반은 진짜 실패(되묻기, 의미 붕괴).
2. **화자 혼동 2~3종 잔존** — `"퇴근길 막히면 내가 대신 가줄게"`(할 수 없는 행동 약속)는
   학습 데이터를 보강해도 남았다. 원본에는 없던 실패라 LoRA 가 유발한 것이다.
3. **환각은 부분 개선에 그친다** — 42%→25%. 위치·거리 질문은 프롬프트·학습으로 완전히
   막히지 않는다. **상태머신이 위치 질문을 가로채는 아키텍처 해법이 여전히 필요하다**
   (FINDINGS §4-④, `docs/drowsiness-levels.md`).
4. **회복 지표는 n=30** — 원본과 CI 가 겹쳐 동등으로 본다. 차이를 주장하려면 표본이 더 필요.

## 배포 전 확인 절차 (순서대로 — 앞 단계가 실패하면 뒤는 무의미)

**① 환경 확인** — kanana-2 는 커스텀 아키텍처라 transformers 4.57+ 가 필요하다
(이원화 완료분 기준).

```bash
docker compose run --rm --entrypoint python voice-ai -c \
  "import transformers; print(transformers.__version__)"    # 4.57 이상이어야 함
```

**② LLM 단독 확인** (STT·TTS 없이 — 문제를 LLM 으로 좁힌다, GPU 필요)

```bash
docker run --rm --gpus all -v "<repo>/ilona-voice-ai:/app" llm-bench \
  python bench/bench_llm.py --model-dir models/kanana-lora-v3-merged --precision bf16 \
    --persona bench/personas/v2-daughter.txt --prompts bench/prompts_lora_holdout.jsonl \
    --reps 3 --label deploy_check
```

`results/deploy_check.summary.md` 의 **권고 유지 60% 이상 / 철회 10% 이하**면 정상이다.
크게 다르면 `.env` 의 정밀도나 페르소나 경로가 틀린 것이다.

**③ 서버 기동 확인**

```bash
docker compose up -d && curl -fsS localhost:8000/ready
grep "LLM 로드 완료" logs/app.log       # 모델명·정밀도가 기대와 같은지
```

**④ 실제 대화 왕복** — 졸음 2단계 + 거부 발화로 권고를 유지하는지 귀로 확인

```bash
curl -X POST localhost:8000/voice -F "file=@utt.wav" \
     -F 'context={"schema_version":1,"drowsiness_level":2,"previous_level":2,
                  "warning_count":2,"conversation_mode":"drowsiness_followup",
                  "response_goal":"maintain_recommendation"}' -D - -o out.wav
```

응답 헤더 `X-LLM-Text` 에 권고 문장(`"...쉬자"`, `"...세우자"`)이 있어야 한다.
`"알겠어."` 한 마디만 오면 **LoRA 가 안 걸린 것** — ①②를 다시 본다.

## 자주 나올 실패와 원인

| 증상 | 원인 |
|---|---|
| 기동 시 `FileNotFoundError: .../personas/...` | 페르소나 경로 오타. `bench/` 경로는 컨테이너에 없다 → `server/personas/daughter.txt` |
| `KeyError: 'kanana2_tiny'` 또는 아키텍처 인식 실패 | transformers < 4.57 이거나 `modeling_kanana2_tiny.py` 누락 |
| 로드는 되는데 응답이 `"알겠어."` 뿐 | 모델 경로가 여전히 Qwen. `.env` 가 안 읽혔는지 확인(`docker compose config` 로 렌더 결과 확인) |
| 로드는 되는데 **권고 유지가 40% 밑** | ① 로그 정밀도가 `4bit` (양자화가 LoRA 를 지운다) ② 페르소나가 daughter 가 아님 ③ few-shot 이 켜져 있음 ④ 샘플링이 다름 — **로그 한 줄에 넷 다 나온다** |
| 존댓말이 섞여 나옴 | 페르소나가 daughter 가 아니다. LoRA 는 홀드아웃 96턴에서 존댓말 0건이라 few-shot 없이도 반말이 유지된다 |
| 응답이 정형 문구로 반복됨 | `repetition_penalty` 가 1.0 으로 소실됐는지 먼저 확인(로그). 1.05 로 복구해도 남으면 `temperature` 0.4 폴백 |
| VRAM 부족 | 정밀도가 bf16 이 아닌지, STT 가 large-v3 인지 확인 (합계 약 6.1GB 필요). LLM 을 4bit 로 내리지 말고 STT 를 medium 으로 내린다 |
| 응답이 2문장으로 잘려 들림 | `ILONA_LLM_MAX_SENTENCES_PER_TURN` 을 2 이상으로 올린 경우. 1로 되돌린다 |

## 재현 (재학습이 필요할 때)

```bash
docker run --rm --gpus all -v "<repo>/ilona-voice-ai:/app" llm-bench \
  bash -c "pip install -q peft && python bench/train_lora.py --epochs 3 \
           --out-dir models/lora-v3 --merge-out models/kanana-lora-v3-merged"
```

학습 데이터: `bench/prompts_lora_train.jsonl` + `bench/answers_lora_train.jsonl`
(93 시나리오 / 102 예제 — 안전 55 + 일상 35 + 회복 20 등).
정답을 고쳤으면 **반드시** `python bench/check_answers.py` 로 4관문을 통과시킬 것.
홀드아웃(`prompts_lora_holdout.jsonl`)은 **절대 학습에 넣지 말 것** — 넣으면 위 수치가 무의미해진다.
