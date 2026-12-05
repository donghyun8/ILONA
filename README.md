<div align="center">

# ILONA · 일오나

**졸음 징후를 읽고, 개입 이후의 회복까지 확인하는 AIoT 동반자**

카메라의 관찰을 경고·대화·휴게소 안내로 연결합니다.<br>
차량 Edge가 감지와 개입을 맡고, GPU 서버가 음성 대화를 처리하는 운전자 보조 프로토타입입니다.

`Jetson Orin Nano` · `MediaPipe` · `FastAPI` · `Whisper` · `Kanana` · `GPT-SoVITS` · `Android` · `Pico`

[음성 최적화 기여](#내-주요-기여--음성-e2e-통합계측최적화) · [TTS 샘플](#tts-목소리-샘플) · [화면과 제작 과정](#화면과-제작-과정) · [동작 구조](#동작-구조) · [성능 기록](#성능-기록) · [실행](#실행) · [원본 이력](#원본-이력)

**음성 대화 E2E 평균 10.23초 → 2.25초 · 78.0% 감소**<br>
마지막 유성 프레임 → 첫 재생 ACK · 초기 3턴 / 후속 대화 18턴

</div>

## 내 주요 기여 — 음성 E2E 통합·계측·최적화

STT·LLM·TTS를 연결해 대화가 되게 만드는 것에서 시작했습니다. 초기 연속 대화는 사용자 발화가 끝난 뒤 첫 응답이 나오기까지 평균 **10.23초**가 걸렸습니다. 이후 음성 파이프라인의 통합과 계측을 맡아, Edge 구현과 서버 담당자와의 연동을 통해 대기 구간을 줄였습니다.

- **측정:** VAD 대기부터 서버 응답·디코딩·첫 재생까지 나눠 병목을 추적했습니다.
- **입력:** soft/hard endpoint, 발화 재개·취소 처리를 정리하고 20ms PCM을 보내 말하는 동안 STT가 진행되도록 연동했습니다.
- **추론·출력:** LLM 이력·응답 길이를 통제한 A/B와 TTS PCM 스트리밍을 연결했습니다.
- **재생·안정성:** HTTPS·AudioWorklet 폴백, Pico ACK, 연결 유지·복구를 점검했습니다.
- **응답 전략:** 정형 경고는 템플릿·캐시로, 자유 대화는 생성 경로로 분리했습니다.

![원본 로그에서 다시 계산한 음성 응답 지연](docs/media/voice-latency.svg)

개발 당시 날짜별 운영 기록을 재집계한 결과입니다. 표본과 실행 조건이 달라 각 변화량을 한 가지 변경의 효과로 단정하지 않습니다. 최종 대화 18건과 서버 경고 14건도 구분했습니다.

**[어떤 문제를 어떻게 줄였는지: 기여·설계·실험 과정](docs/VOICE_LATENCY.md)** · [원본 로그 근거와 재집계 CSV](docs/evidence/voice-latency/README.md)

## TTS 목소리 샘플

실제 Edge 자료에 남아 있던 프로젝트 캐릭터 음성입니다. 기존에 렌더링된 WAV 원본을 그대로 가져왔습니다.

| 인사 · 3.14초 | 깨우기 · 2.58초 | 대화 유도 · 5.64초 | 휴식 안내 · 5.20초 |
| :---: | :---: | :---: | :---: |
| [듣기·다운로드](docs/audio/01-greeting.wav) | [듣기·다운로드](docs/audio/02-wake-up.wav) | [듣기·다운로드](docs/audio/03-conversation.wav) | [듣기·다운로드](docs/audio/04-rest-stop.wav) |

미리 생성한 시연 음원으로, 실시간 응답 지연을 측정한 녹음과 구분합니다. [음원 출처·형식·SHA-256](docs/audio/README.md)

## 화면과 제작 과정

### 얼굴 랜드마크와 상태 지표

얼굴의 눈·입·자세를 관찰하고 시간 구간의 상태를 평가합니다. 아래는 프로젝트 자료에서 선택한 화면이며, 표시된 수치는 각 캡처 장면의 값입니다.

| 모니터링 화면 A | 모니터링 화면 B |
| :---: | :---: |
| ![랜드마크·EAR·MAR를 표시한 화면 A](docs/media/monitoring-a.png) | ![랜드마크·PERCLOS를 표시한 화면 B](docs/media/monitoring-b.png) |
| EAR `0.252` · MAR `0.027` | EAR `0.044` · MAR `0.010` |

### 인형 오디오 장치와 회로 제작

Edge의 판단을 실제 소리와 LED 출력으로 전달하기 위해 Pico·I2S 앰프·스피커를 연결했습니다.

| 인형·스피커 배선 | 회로 조립·납땜 |
| :---: | :---: |
| ![인형과 스피커·Pico 회로를 연결하는 과정](docs/media/assembly.png) | ![회로를 조립하고 납땜하는 과정](docs/media/soldering.jpg) |

[선택 자료와 원본 출처](docs/DEMO.md) · [이미지 처리 기록](docs/MEDIA.md)

## 동작 구조

```mermaid
flowchart LR
    C[카메라 · 마이크] --> E[Jetson Edge<br>관찰 · 상태 평가 · 개입 판단]
    E -->|USB CDC · PCM| P[Pico<br>스피커 · LED]
    E <-->|음성 스트리밍| V[GPU 음성 서버<br>STT → LLM → TTS]
    A[Android 앱<br>화면 · GPS · 지도/전화] <-->|로컬 UI · 이벤트| E
    E <-->|위치 · 휴게소 후보| B[휴게소 백엔드<br>Spring Boot · PostGIS]
```

1. **관찰:** 얼굴 랜드마크와 개인별 캘리브레이션으로 눈·입·자세의 변화를 확인합니다.
2. **개입:** 상태머신이 경고·대화·휴식 안내를 단계적으로 연결합니다.
3. **재평가:** 개입 뒤 회복 여부를 확인해 관찰 상태로 돌아가거나 다음 단계로 진행합니다.
4. **장애 대응:** 외부 음성 서버에 연결되지 않아도 Edge의 감지와 로컬 경고 경로를 유지하도록 구성했습니다.

스마트폰은 화면과 GPS, 연결망, 지도·전화 연동을 담당합니다. 음성 추론은 GPU 서버로 분리하고, Pico는 인형의 물리 출력을 담당합니다.

| 파트 | 담당 기능 | 소스 |
| --- | --- | --- |
| Edge | 랜드마크·졸음 판정, 개입 사다리, 오디오·이벤트 통합 | [Edge/](Edge/) |
| Voice | Whisper STT, Kanana LLM, GPT-SoVITS TTS, 스트리밍 | [Voice-Server/](Voice-Server/) |
| App | Android WebView, GPS, Orin 탐색, 지도·전화 인텐트 | [App/](App/) |
| Backend | 위치 기반 휴게소 검색·추천 API | [backend/](backend/) |
| MCU | Pico USB 수신, I2S 스피커, LED | [MCU/](MCU/) |

[전체 기술 설명](docs/TECHNICAL_OVERVIEW.md) · [통합 포팅 매뉴얼](exec/README.md)

## 성능 기록

발화 종료부터 첫 재생까지의 대화 E2E는 원본 로그를 다시 집계했습니다. 경고·통제 실험은 측정 경로를 구분해 표시합니다.

| 계측 대상 | 기록 | 근거 |
| --- | --- | --- |
| 대화 E2E · 날짜별 평균 | `10.23초(n=3) → 3.43초(n=144) → 2.83초(n=58) → 2.25초(n=18)` | [계측 CSV·집계](docs/evidence/voice-latency/README.md) |
| 서버 경고 · 08-05 별도 경로 | `1.27초(n=14)` | [이벤트 분류 근거](docs/evidence/voice-latency/provenance.json) |
| 고정 응답 30쌍 · 마지막 PCM → 첫 WAV | REST 평균 `1476.4ms` → 스트리밍 `1117.5ms` | [당시 통제 A/B 보고서](Edge/drowsy/docs/11_fixed_reply_streaming_ab_report_20260730.md) |
| 로컬 캐시 · 1차 개입 경로 | 약 `85ms` 기록 | [연결 안정화·계측 기록](Edge/drowsy/docs/33_conversation_quality_and_connection_stability_20260807.md) |

날짜별 대화 기록은 발화·응답을 고정한 A/B가 아닙니다. 이번 정리에서는 기존 로그를 검증했으며 장비 성능을 새로 측정하지 않았습니다. [지표 정의와 남은 병목](docs/VOICE_LATENCY.md)

## 실행

여러 장치와 모델을 연결하는 구조입니다. 아래 순서로 파트를 준비합니다.

1. GPU 음성 서버의 STT·LLM·TTS 자산과 설정을 준비합니다.
2. 휴게소 백엔드와 PostgreSQL/PostGIS를 구성합니다.
3. Jetson에 카메라·마이크·Edge 런타임을 연결합니다.
4. Pico 펌웨어와 스피커 배선을 확인합니다.
5. Android 앱을 연결하고 개인별 캘리브레이션 후 통합 흐름을 확인합니다.

[실행 가이드와 문서 탐색](docs/SETUP.md)에서 시작합니다. 모델 가중치와 실제 장치, 현재 환경의 주소·자격 정보는 별도로 준비해야 합니다.

## 원본 이력

GitLab 원본 **19커밋의 ID·작성자·날짜·병합 관계를 그대로 보존**했습니다.

- [`main`](https://github.com/donghyun8/ILONA/tree/main): 원본 코드 위에 소개 문서와 선택한 사진을 추가한 정리본
- [`master`](https://github.com/donghyun8/ILONA/tree/master): GitLab 원본 tip 그대로
- [`gitlab-history`](https://github.com/donghyun8/ILONA/commits/gitlab-history/): 원본 커밋 이력을 보는 진입점

[커밋 목록·복원 안내](docs/HISTORY.md) · [Drive 원본 자료](https://drive.google.com/drive/folders/1Yhml0mYOwyIAQyD9hUKJ4frDBgYQoUHl)

원본 코드와 문서에는 `IRONA`, `1LONA` 표기도 함께 사용됩니다. 저장소는 private으로 유지합니다.
