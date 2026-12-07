<div align="center">

# ILONA · 일오나

**졸음 징후를 읽고, 개입 이후의 회복까지 확인하는 AIoT 동반자**

카메라의 관찰을 경고·대화·휴게소 안내로 연결합니다.<br>
차량 Edge가 감지와 개입을 맡고, GPU 서버가 음성 대화를 처리하는 운전자 보조 프로토타입입니다.

`Jetson Orin Nano` · `MediaPipe` · `FastAPI` · `Whisper` · `Kanana` · `GPT-SoVITS` · `Android` · `Pico`

[음성 최적화 기여](#내-주요-기여--음성-e2e-통합계측최적화) · [TTS 샘플](#tts-목소리-샘플) · [화면과 제작 과정](#화면과-제작-과정) · [동작 구조](#동작-구조) · [성능 기록](#성능-기록) · [실행](#실행) · [개발 이력](#개발-이력)

**음성 대화 E2E 평균 10.23초 → 2.25초 · 78.0% 감소**

</div>

## 내 주요 기여 — 음성 E2E 통합·계측·최적화

STT·LLM·TTS를 연결해 대화가 되게 만드는 것에서 시작했습니다. 초기 연속 대화는 사용자 발화가 끝난 뒤 첫 응답이 나오기까지 평균 **10.23초**가 걸렸습니다. 이후 음성 파이프라인의 통합과 계측을 맡아, Edge 구현과 서버 담당자와의 연동을 통해 대기 구간을 줄였습니다.

- **측정:** VAD 대기부터 서버 응답·디코딩·첫 재생까지 나눠 병목을 추적했습니다.
- **입력:** soft/hard endpoint, 발화 재개·취소 처리를 정리하고 20ms PCM을 보내 말하는 동안 STT가 진행되도록 연동했습니다.
- **추론·출력:** LLM 이력·응답 길이를 통제한 A/B와 TTS PCM 스트리밍을 연결했습니다.
- **재생·안정성:** HTTPS·AudioWorklet 폴백, Pico ACK, 연결 유지·복구를 점검했습니다.
- **응답 전략:** 정형 경고는 템플릿·캐시로, 자유 대화는 생성 경로로 분리했습니다.

![음성 응답 지연 개선](docs/media/voice-latency.svg)

**[음성 파이프라인 최적화 과정](docs/VOICE_LATENCY.md)** · [성능 기록](docs/evidence/voice-latency/README.md)

## TTS 목소리 샘플

인사·졸음 경고·대화 유도·휴식 안내를 위한 프로젝트 캐릭터의 TTS 음성입니다.

| 인사 · 3.14초 | 깨우기 · 2.58초 | 대화 유도 · 5.64초 | 휴식 안내 · 5.20초 |
| :---: | :---: | :---: | :---: |
| [듣기·다운로드](docs/audio/01-greeting.wav) | [듣기·다운로드](docs/audio/02-wake-up.wav) | [듣기·다운로드](docs/audio/03-conversation.wav) | [듣기·다운로드](docs/audio/04-rest-stop.wav) |

[음성 샘플 설명](docs/audio/README.md)

## 화면과 제작 과정

### 얼굴 랜드마크와 상태 지표

얼굴의 눈·입·자세를 관찰하고 EAR·MAR·PERCLOS 등 시간 구간의 상태 지표를 평가합니다.

| 모니터링 화면 A | 모니터링 화면 B |
| :---: | :---: |
| ![랜드마크·EAR·MAR를 표시한 화면 A](docs/media/monitoring-a.png) | ![랜드마크·PERCLOS를 표시한 화면 B](docs/media/monitoring-b.png) |
| EAR `0.252` · MAR `0.027` | EAR `0.044` · MAR `0.010` |

### 인형 오디오 장치와 회로 제작

Edge의 판단을 실제 소리와 LED 출력으로 전달하기 위해 Pico·I2S 앰프·스피커를 연결했습니다.

| 인형·스피커 배선 | 회로 조립·납땜 |
| :---: | :---: |
| ![인형과 스피커·Pico 회로를 연결하는 과정](docs/media/assembly.png) | ![회로를 조립하고 납땜하는 과정](docs/media/soldering.jpg) |

[시연 화면과 하드웨어](docs/DEMO.md)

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

발화 종료부터 첫 음성 재생까지의 대화 응답 지연을 추적하고, 입력 스트리밍·출력 재생·상황별 응답 경로를 개선했습니다.

| 계측 대상 | 기록 | 근거 |
| --- | --- | --- |
| 대화 E2E · 날짜별 평균 | `10.23초 → 3.43초 → 2.83초 → 2.25초` | [음성 지연 기록](docs/evidence/voice-latency/README.md) |
| 서버 경고 | 평균 `1.27초` | [경고·대화 기록](docs/evidence/voice-latency/README.md) |
| 고정 응답 30쌍 · 마지막 PCM → 첫 WAV | REST 평균 `1476.4ms` → 스트리밍 `1117.5ms` | [당시 통제 A/B 보고서](Edge/drowsy/docs/11_fixed_reply_streaming_ab_report_20260730.md) |
| 로컬 캐시 · 1차 개입 경로 | 약 `85ms` 기록 | [연결 안정화·계측 기록](Edge/drowsy/docs/33_conversation_quality_and_connection_stability_20260807.md) |

[구간별 병목과 개선 과정](docs/VOICE_LATENCY.md)

## 실행

여러 장치와 모델을 연결하는 구조입니다. 아래 순서로 파트를 준비합니다.

1. GPU 음성 서버의 STT·LLM·TTS 자산과 설정을 준비합니다.
2. 휴게소 백엔드와 PostgreSQL/PostGIS를 구성합니다.
3. Jetson에 카메라·마이크·Edge 런타임을 연결합니다.
4. Pico 펌웨어와 스피커 배선을 확인합니다.
5. Android 앱을 연결하고 개인별 캘리브레이션 후 통합 흐름을 확인합니다.

[실행 가이드와 문서 탐색](docs/SETUP.md)에서 시작합니다. 모델 가중치와 실제 장치, 현재 환경의 주소·자격 정보는 별도로 준비해야 합니다.

## 개발 이력

- [`main`](https://github.com/donghyun8/ILONA/tree/main): 코드와 프로젝트 문서
- [`master`](https://github.com/donghyun8/ILONA/tree/master): GitLab 개발 브랜치
- [`gitlab-history`](https://github.com/donghyun8/ILONA/commits/gitlab-history/): 개발 커밋 이력

[커밋 목록](docs/HISTORY.md) · [프로젝트 자료](https://drive.google.com/drive/folders/1Yhml0mYOwyIAQyD9hUKJ4frDBgYQoUHl)

코드와 문서에는 `IRONA`, `1LONA` 표기도 함께 사용됩니다.
