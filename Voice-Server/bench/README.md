# LLM 교체 비교 벤치

Qwen2.5-3B(현행) ↔ Kanana 후보들을 **서버와 동일 조건**으로 비교한다.
STT/TTS 는 빼고 LLM 입출력만 잰다 — 생성 코드는 `server/llm_service.py` 의
`generate_stream()` 을 그대로 재사용하므로 (모델 주입만 벤치가 함),
페르소나·히스토리·1문장 컷·80토큰·temperature 가 전부 실서비스와 같다.

| 비교 대상 | 폴더 | 비고 |
|---|---|---|
| Qwen2.5-3B-Instruct | `models/Qwen2.5-3B-Instruct` | 기준선 (현행 서버) |
| kanana-2-1.3b-instruct | `models/kanana-2-1.3b-instruct` | 커스텀 아키텍처 (trust_remote_code 자동) |
| kanana-2-3b-instruct | `models/kanana-2-3b-instruct` | Qwen3 아키텍처 |
| kanana-1.5-2.1b-instruct-2505 | `models/kanana-1.5-2.1b-instruct-2505` | **transformers 4.50 호환 = 지금 서버에 바로 투입 가능한 유일한 Kanana** |

## 실행

빌드 (1회):

```powershell
cd <ilona-voice-ai 경로>
docker build -t llm-bench bench
```

모델별 실행 (프롬프트 24개 × 3반복, 수 분):

```powershell
docker run --rm --gpus all -v "${PWD}:/app" llm-bench `
  python bench/bench_llm.py --model-dir models/kanana-2-1.3b-instruct
```

`--model-dir` 만 바꿔 4개 모델을 각각 돌린다. 기본은 4bit(프로덕션 조건).
양자화 손실 확인용으로 `--precision bf16` 추가 실행 가능 (1.3b는 6GB GPU 에서도 됨).

## 결과

- `bench/results/<모델>_<precision>.summary.md` — 요약(첫 문장 지연, 오염률) + 전체 출력표
- `bench/results/<모델>_<precision>.records.jsonl` — 생성 1건당 1레코드 (기계 처리용)

**사람 채점**: summary.md 의 출력표를 모델명 가리고 나눠 보면 블라인드 비교가 된다.
같은 (프롬프트, rep)는 같은 시드를 쓰므로 모델 간 조건이 맞춰져 있다.

## 주의

- **GPU 를 혼자 쓰는 상태에서 잴 것** — 다른 GPU 프로세스가 있으면 지연이 오염된다
- 프롬프트셋은 실기기(젯슨) 대화에서 수집한 실제 STT 텍스트 기반 —
  `stt-noise-*` 는 STT 오인식 원문 그대로라 강건성 테스트용이다
- kanana-2 를 **서버에 투입**하려면 별도 공사 필요: 서버는 GPT-SoVITS 때문에
  transformers 4.50 고정 → TTS 서브프로세스 venv 분리로 이원화해야 한다
  (벤치는 자체 이미지라 무관). kanana-2 사용 시 "Powered by Kanana" 표기 의무
- 결과 폴더는 커밋하지 않는다 (`bench/results/` gitignore)
