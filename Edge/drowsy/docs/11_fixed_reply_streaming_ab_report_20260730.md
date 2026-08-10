# 고정응답 REST 대 Streaming 통제 A/B 보고서

## 결론

이번 재측정은 입력 Streaming 효과를 판단하는 데 유효하다.

REST와 Streaming 모두 STT 이후 LLM을 생략하고 같은 문장
`"안전운전해."`를 Microsoft Heami로 합성했다. 30쌍 모두 응답 문구,
`113,612 bytes`와 WAV 전체 SHA-256이 일치했다.

마지막 PCM부터 첫 WAV까지 Streaming이 30/30회 모두 빨랐다.

```text
평균 단축                    358.9ms
평균 단축률                   24.3%
쌍별 단축 중앙값             341.5ms
쌍별 평균 단축 95% 근사 CI   313.6~404.2ms
최소 단축                    154.1ms
최대 단축                    588.6ms
```

따라서 현재 1.8초 입력과 이 서버 조건에서는 입력 Streaming의 실사용 기대
이득을 약 `0.3~0.4초`로 판단할 수 있다.

## 1. 통제 조건

측정 전 `/ready`:

```text
ready=true
ab_fixed_reply_enabled=true
ab_fixed_reply_text="안전운전해."
```

실험:

```text
입력 WAV          동일한 1.8초 "하나 둘 셋"
REST              마지막 PCM 기준 600ms 뒤 POST /voice
Streaming         발화 중 20ms PCM 지속 전송, 600ms hard commit
횟수              REST 30회, Streaming 30회
순서              매 쌍마다 선행 경로 교대
LLM               양쪽 모두 실행하지 않음
TTS               양쪽 Microsoft Heami, 완성 WAV
휴대폰 런타임     측정 중 중지
```

고정응답 검증:

```text
STT text 일치                 30/30
LLM/fixed text 일치           30/30
WAV bytes 일치                30/30
WAV SHA-256 일치              30/30
llm_executed=false            양쪽 30/30
ab_fixed_reply=true           양쪽 30/30
```

WAV SHA-256:

```text
882becc4e3e902fb5d4b8c62a1a9075c9f3d5d7eccb3f5708121dd3fb9abbf72
```

따라서 이전 측정의 세션 히스토리·가변 LM 문장·가변 TTS 길이 혼입이 제거됐다.

## 2. 핵심 결과

### 마지막 PCM → 첫 WAV

| 지표 | REST | Streaming | 단축 |
|---|---:|---:|---:|
| mean | 1476.4ms | 1117.5ms | 358.9ms |
| p50 | 1500.0ms | 1118.5ms | 381.5ms |
| p95 | 1672.3ms | 1227.0ms | 445.3ms |
| max | 1676.9ms | 1237.1ms | 439.8ms |

집계 평균 기준 `24.3%` 단축이다. p95도 약 `26.6%` 줄어 tail latency
개선까지 관측됐다.

### hard endpoint → 첫 WAV

| 지표 | REST | Streaming | 단축 |
|---|---:|---:|---:|
| mean | 875.7ms | 516.9ms | 358.8ms |
| p50 | 899.3ms | 517.9ms | 381.4ms |
| p95 | 1071.6ms | 626.7ms | 444.9ms |
| max | 1076.1ms | 636.6ms | 439.5ms |

600ms hard endpoint 조건이 양쪽에서 같으므로, 두 표의 평균 차이가 거의 같은
것이 정상이다.

### 쌍별 결과

```text
Streaming 빠름       30
동일                  0
Streaming 느림        0

쌍별 단축 p05       193.0ms
쌍별 단축 p50       341.5ms
쌍별 단축 p95       553.2ms
```

## 3. 지연이 줄어든 구간

서버가 제공한 값:

```text
REST request → 완성 응답 평균              827.7ms
Streaming hard endpoint → STT final 평균   142.8ms
Streaming hard endpoint → reply 평균       466.2ms
```

REST 처리와 Streaming hard→reply의 차이는 약 `361.4ms`로 클라이언트에서
관측한 `358.9ms`와 거의 같다. 네트워크나 응답 WAV 길이가 아니라 서버가
발화 중 STT를 선행 처리한 구간에서 이득이 발생했다는 근거다.

Streaming에서 STT final 이후 고정 TTS 응답까지는 평균 약 `323.4ms`다.
이를 같은 downstream 비용으로 보면 REST는 hard 이후 STT·전처리에 더 많은
시간을 사용했고, Streaming은 남은 STT final 작업을 평균 `142.8ms`에
끝냈다고 해석할 수 있다. 이 단락은 단계 timing을 이용한 추론이다.

## 4. 실행 순서 영향

선행 경로별 평균 단축:

```text
REST → Streaming 순서       274.2ms
Streaming → REST 순서       443.7ms
```

두 순서 모두 Streaming이 빨라 방향성은 확실하다. 다만 직전 요청의 서버
상태나 route 전환 영향으로 효과 크기가 달라졌다. 따라서 발표에서는 균형
평균 `358.9ms`를 사용하되, 보수적으로 `약 0.27~0.44초 범위`도 함께 밝히는
것이 안전하다.

추가로 완전히 격리된 수치를 원하면 각 요청 사이 cooldown을 늘린 반복 실험을
할 수 있다. 현재 결과의 Streaming 우세 결론은 순서별 하위 그룹에서도
동일하다.

## 5. 추적 가능성

```text
REST trace ID                 30/30
Streaming session ID          30/30
Streaming utterance ID        30/30
원본 요청 기록                60개
```

REST 응답 헤더에는 `X-LLM-Executed=false`, `X-AB-Fixed-Reply=true`,
trace/request ID가 저장됐다. Streaming의 `reply_metadata`에는 같은 플래그와
서버 timing이 저장됐다.

서버에는 `lm_start/end`, `tts_start/first_pcm/end`와 trace ID 로그가 있으므로
필요하면 이 폴더의 ID로 서버 로그를 교차 조회할 수 있다. 고정응답 모드에서는
LM을 생략하므로 LM 구간은 실행되지 않는다.

## 6. 증거 파일

```text
/home/orin/ilona-drowsy/logs/voice_ab_fixed_20260730_173611/
  RUN_CONTEXT.md
  ready_snapshot.json
  summary.json
  paired_analysis.json
  turns.jsonl
```

`summary.json`과 `paired_analysis.json` 모두:

```text
classification=transport-controlled
valid_for_streaming_performance_claim=true
fixed_reply_control_passed=true
```

## 7. 주장 가능한 범위

가능:

```text
고정 downstream 통제 30쌍에서 입력 Streaming이 30/30 우세
마지막 PCM→첫 WAV 평균 358.9ms, 24.3% 단축
p95 445.3ms 단축
동일 STT 결과와 동일 출력 WAV 유지
```

불가능:

```text
동적 LLM을 포함한 실제 전체 대화도 정확히 358.9ms 단축
모든 길이·모든 네트워크·모든 서버 부하에서 같은 효과 보장
TTS가 PCM chunk로 선재생됨
```

실제 전체 파이프라인은 매 회 양쪽 히스토리를 초기화하고
`do_sample=false`로 맞춘 별도 30회 실험이 필요하다.

## 8. 운영 복귀 주의

현재 서버는 A/B 고정응답 모드라 실제 LLM 답변이 나오지 않는다.

실사용 복귀 시 서버 `.env`:

```text
ILONA_AB_FIXED_REPLY_ENABLED=false
```

로 바꾸고 서버를 재기동해야 한다.
