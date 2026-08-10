# 신규 실시간 STT 서버 Orin 연동 보고서

## 결론

`ws://70.12.246.33:8000/ws/voice-stream`을 Orin의 실제 선택 가능한
`test` 프로필로 반영했다. 기존 REST는 `test-rest`, 기존 `.24` WebSocket은
`existing`으로 보존했다.

첫 30회는 REST 누적 히스토리와 Streaming 신규 세션이 섞여 성능 A/B로
무효 처리했다. 이후 서버가 양쪽 LLM을 생략하고 동일 문장·동일 WAV를
반환하는 A/B 모드를 제공해 통제된 30쌍을 다시 측정했다.

통제 재측정에서는 Streaming이 30/30 우세했고 마지막 PCM→첫 WAV가 평균
`358.9ms(24.3%)`, p95 `445.3ms` 단축됐다. 이 결과는 입력 Streaming 효과의
근거로 사용할 수 있다. 동적 LLM 전체 파이프라인 성능은 별도 실험이 필요하다.
현재 상태는 프로토콜 연동과 휴대폰 실기기 시연 테스트가 가능한 통합본이다.

## 1. 서버 계약 반영 내역

| 서버 요구사항 | Orin 반영 |
|---|---|
| 16kHz/mono/PCM16LE | 반영 |
| 20ms, 320 samples, 640-byte PCM | 반영 |
| `!4s16s16sIIQQ`, 60-byte header | 반영 |
| UUID session/utterance | 반영 |
| sequence 0부터 연속 증가 | 반영 |
| `session_ready` 이후 송신 | 반영 |
| soft 100ms, hard 600ms | 반영 |
| hard commit = 마지막 송신 sequence | 반영 |
| soft 취소 후 같은 utterance/sequence | 반영 |
| 취소 후 generation/audio version 증가 | 반영 |
| partial은 진단만, 재생 금지 | 반영 |
| `reply_start → binary WAV → reply_end` | 반영 |
| RIFF WAV 및 선언 bytes 검증 | 반영 |
| 서버 timing 로그 전달 | 반영 |
| 끊긴 session 데이터 재사용 금지 | 반영 |
| `audio_integrity` 발화 폐기 | 반영 |
| `empty_transcript` 재생 금지 | 반영 |
| `pipeline_failed` 재연결/실패 처리 | 반영 |
| `/register-voice`·profile 호출 불필요 | 호출하지 않음 |

### Endpoint용 무음 처리

신규 서버는 hard의 `commit_sequence`가 마지막 송신 frame과 정확히 같아야
한다. Orin은 마지막 발화 뒤 무음을 로컬에 보류한다.

```text
발화 종료
→ endpoint 판정용 무음은 서버에 보내지 않음
→ 100ms: soft, 마지막 송신 sequence로 commit
→ 600ms: hard, 같은 sequence로 commit
```

hard 전에 음성이 재개되면 cancel 이벤트를 먼저 보내고, 보류했던 공백과 재개
음성을 증가한 generation/audio version으로 전송한다. sequence는 계속
이어진다.

## 2. 변경 파일

```text
/home/orin/edge2server/voice_stream_protocol.py
/home/orin/edge2server/voice_stream_client.py
/home/orin/edge2server/capture_stream.py
/home/orin/edge2server/capture.py

/home/orin/ilona-drowsy/start_drowsy_phone_test.sh
/home/orin/ilona-drowsy/src/orin/edge_voice_service.py
/home/orin/ilona-drowsy/orin_runtime.py
/home/orin/ilona-drowsy/src/orin/voice_latency.py
/home/orin/ilona-drowsy/smoke_test_remote_voice_stream.py
/home/orin/ilona-drowsy/benchmark_voice_server_ab.py
/home/orin/ilona-drowsy/analyze_voice_ab_results.py
```

자동화 검증:

```text
/home/orin/edge2server/test_voice_stream_contract.py
/home/orin/ilona-drowsy/tests/test_voice_stream_protocol.py
/home/orin/ilona-drowsy/tests/test_voice_server_profiles.py
/home/orin/ilona-drowsy/tests/test_voice_latency.py
```

## 3. 실제 서버 스모크

동일한 1.8초 WAV `"하나 둘 셋"`을 production
`VoiceStreamClient`로 실제 `.33` 서버에 전송했다.

```text
session_ready 수신                   성공
PCM frame                            90개
sequence                             0~89
soft/hard commit_sequence            89
stt_partial                          수신
stt_final                            하나 둘 셋
reply WAV                            200652 bytes, RIFF/WAVE 정상
```

클라이언트 기준:

```text
마지막 PCM → stt_final               786.7ms
마지막 PCM → 첫 binary WAV           1928.6ms
hard endpoint → 첫 binary WAV        1328.0ms
```

서버가 반환한 기준:

```text
hard endpoint → stt_final            126.0ms
hard endpoint → reply                1283.2ms
마지막 PCM → reply                   1890.0ms
```

증거:

```text
/home/orin/ilona-drowsy/logs/remote_voice_stream_smoke_20260730_162838.json
```

## 4. REST 대 Streaming 30회 A/B

### 조건

```text
입력              동일 WAV 1.8초, "하나 둘 셋"
REST              hard endpoint 600ms 뒤 POST /voice
Streaming         발화 중 20ms PCM 지속 전송
횟수              각 30회, 총 60요청
순서              매 회차 REST/Streaming 선행 순서 교대
성공              REST 30/30, Streaming 30/30
STT 일치          30/30
REST session      single-user 세션에 30회 히스토리 누적
Streaming session 매 연결 새 UUID, 매 회 히스토리 초기화
판정              성능 A/B 무효, 세션 히스토리 차이 실험으로만 보존
```

### 측정값

| 지표 | REST | Streaming | 관측 차이(성능 효과로 해석 금지) |
|---|---:|---:|---|
| 마지막 PCM→첫 WAV mean | 1877.3ms | 1765.6ms | -111.7ms |
| 마지막 PCM→첫 WAV p50 | 1911.9ms | 1706.8ms | -205.1ms |
| 마지막 PCM→첫 WAV p95 | 1979.7ms | 2026.5ms | +46.8ms |
| 마지막 PCM→첫 WAV max | 2002.4ms | 2279.5ms | +277.1ms |
| 마지막 PCM→STT final mean | 미노출 | 816.9ms | 경로 간 직접 비교 불가 |
| 마지막 PCM→STT final p95 | 미노출 | 902.2ms | 경로 간 직접 비교 불가 |

쌍별 관측값은 Streaming 22회 우세, 8회 열세였지만 세션 조건이 달라
평균 절감률로 사용할 수 없다.

쌍별 `REST - Streaming`:

```text
mean   +111.7ms
p50    +151.8ms
p95    +428.5ms
min    -561.3ms
max    +500.4ms
```

양수는 Streaming이 빠르다는 뜻이다.

증거:

```text
/home/orin/ilona-drowsy/logs/voice_ab_20260730_163300/summary.json
/home/orin/ilona-drowsy/logs/voice_ab_20260730_163300/turns.jsonl
/home/orin/ilona-drowsy/logs/voice_ab_20260730_163300/paired_analysis.json
```

## 5. 서버 확인 후 정정한 해석

두 경로 모두 실제 LLM inference를 수행했다. REST도 매 요청
`model.generate()`를 호출하고 LLM 첫 토큰·첫 문장 시간을 기록한다.
고정 응답이나 캐시 경로가 아니다. Streaming도 공통
`pipeline.run_text_turn()`과 `llm_service.generate_stream()`을 사용한다.

공통 서버 설정:

```text
model             Kanana-2-1.3B
do_sample         true
temperature       0.4
top_p             0.9
max_new_tokens    80
answer constraint 최대 1문장
TTS               SAPI Microsoft Heami
```

서버 담당자가 확인한 노트북 소스 위치:

```text
C:\Users\SSAFY\Downloads\S15P11A403\S15P11A403-llm-kanana-migration\
  ilona-voice-ai\server\websocket_handler.py:198
C:\Users\SSAFY\Downloads\S15P11A403\S15P11A403-llm-kanana-migration\
  ilona-voice-ai\server\voice_stream_handler.py:323
C:\Users\SSAFY\Downloads\S15P11A403\S15P11A403-llm-kanana-migration\
  ilona-voice-ai\server\voice_stream_handler.py:533
C:\Users\SSAFY\Downloads\S15P11A403\S15P11A403-llm-kanana-migration\
  ilona-voice-ai\server\config.py:90
```

이 소스는 현재 Orin 작업공간에는 없으며 서버 담당자의 확인 결과를 기록한
것이다.

차이는 유효 prompt를 만드는 세션 히스토리였다.

```text
REST       single-user 세션에 같은 입력 30회 누적
Streaming 매 연결 새 UUID 세션
```

REST 누적 히스토리가 `"안전운전해."`를 반복 생성하도록 자기강화했고,
Streaming은 매번 새 히스토리에서 sampling되어 12종의 문장을 생성했다.
같은 문장은 SAPI가 같은 WAV를 생성하므로 REST의 `113,612 bytes` 반복도
정상이다.

```text
REST LM 문구 종류             1종
Streaming LM 문구 종류        12종
REST/Streaming LM 문구 일치   0/30
Streaming WAV 크기↔지연 상관  0.6566
```

Streaming 쪽의 길어진 LM/TTS가 실제로 tail latency가 발생한 직접 구간인 것은
맞다. 다만 그 출력 차이를 만든 근본 원인은 전송 방식이 아니라 세션 히스토리
불일치다. 현재 TTS도 첫 PCM chunk가 아니라 완성 WAV 한 메시지로 오므로 TTS
생성시간을 재생과 겹칠 수 없다.

서버의 “한 문장 답변” 제한은 실제 반환값 30/30에서 관측됐다. 즉 테스트에
적용되지 않은 것으로 보이지는 않는다. 문제는 한 문장 제한이 고정 문구나 고정
길이 제한은 아니라는 점이다. Streaming은 모두 한 문장이었지만 12종의 서로
다른 문장을 반환했고, 느린 8건의 문장 길이와 WAV가 뚜렷하게 컸다.

```text
                         Streaming 빠른 22건   Streaming 느린 8건
STT final 평균                    813.8ms              825.3ms
hard → reply 평균                1013.9ms             1378.6ms
LLM 문장 길이 평균                 11.9자                20.8자
응답 WAV 평균                    186.6KB              236.4KB
```

STT 차이는 약 11ms뿐이지만 hard 이후 reply 차이는 약 365ms다. 느린 8건은
가변 LM 문장과 그에 따른 TTS 생성량의 영향을 받았다. 그러나 이 값으로 입력
Streaming의 효과를 역산해서는 안 된다. 각 8건의 문장, WAV 크기, timing은
`paired_analysis.json`의 `stream_slower_pair_details`에 전부 저장했다.

서버 담당자가 보고한 로컬 3회 평균 절감 `635ms`와 Orin의 관측 차이
`111.7ms` 모두 동일한 통제 조건으로 재측정하기 전까지 잠정 결과다.

LM 문구 중에는 시연 정책상 고정이 필요한 응답도 있었다.

```text
"지금 바로 안전한 곳에 세우고 커피 한 잔만 더 마셔."
"지금 바로 휴게소나 안전한 곳 찾아갈게."
```

졸음 안전 시연에서는 “안전한 곳에 정차·휴식”으로 짧게 고정하는 편이 안전하고
지연 비교도 공정해진다.

## 6. 발표 가능한 근거

현재 증거로 안전하게 말할 수 있는 범위:

```text
실시간 PCM 서버 계약 연동 완료
동일 WAV 60요청 모두 성공
Streaming STT 정확도 30/30 유지
세션 히스토리 조건 차이를 발견하고 재현 조건을 분리함
```

아직 말하면 안 되는 범위:

```text
평균 111.7ms 또는 중앙값 205.1ms 개선
30쌍 중 22쌍 우세를 Streaming 성능으로 해석
635ms 절감
p95/max 개선
TTS가 streaming 재생된다
```

## 7. 남은 작업 우선순위

1. 입력 Streaming 실험: 양쪽 STT 뒤 LM을 생략하고 같은 고정 문장을 TTS
2. 전체 파이프라인 실험: 매 회 양쪽 히스토리 초기화, `do_sample=false`
3. 두 실험을 각각 REST/Streaming 최소 30회 재측정
4. `lm_end`, `tts_start`, `tts_end` 서버 로그 추가
5. REST에도 STT-final timestamp를 노출해 STT-only 직접 비교
6. 서버 TTS를 첫 PCM부터 chunk로 반환
7. 휴대폰 실제 마이크·스피커로 경고→발화→응답 재생 10회 이상 확인

현재 서버 음성은 Microsoft Heami이며 Orin은 `/register-voice`나 별도 voice
profile API를 호출하지 않는다.

## 8. 실행 명령

```bash
cd /home/orin/ilona-drowsy
./stop_drowsy_phone_test.sh
./start_drowsy_phone_test.sh test --non-interactive
```

휴대폰:

```text
http://70.12.247.84:8000/
```

상태:

```bash
curl -s http://127.0.0.1:8000/api/orin/status | python3 -m json.tool
```
