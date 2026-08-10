# ILONA

> **비전 AI로 운전자의 졸음 징후를 감지하고, 단계적 개입·음성 대화·휴게소 안내까지 연결하는 운전자 안전 보조 시스템**

ILONA는 단순히 졸음을 분류하는 모델이 아니라, 운전자의 상태를 **관찰(Perception) → 판단(Decision) → 개입(Intervention) → 재평가(Re-evaluation)** 하는 Closed-loop Driver Safety System을 목표로 합니다.

카메라 기반 졸음 감지와 안전 상태 판단은 차량 Edge에서 유지하고, 연산량이 큰 STT·LLM·TTS는 GPU Inference Server로 분리했습니다. 스마트폰은 PoC 단계에서 차량용 GNSS·Cellular·HMI를 대체하고, Raspberry Pi Pico는 인형의 스피커·LED 같은 물리 출력을 담당합니다.

---

## 1. 프로젝트 개요

졸음운전에서 중요한 것은 단순히 “졸음을 감지했는가”가 아니라, **감지 이후 운전자가 실제로 회복했는지를 확인하고 필요한 경우 더 강한 개입으로 이어가는 것**입니다.

ILONA는 다음 흐름으로 동작합니다.

```text
운전자 관찰
    ↓
졸음 징후 판정
    ↓
단계적 개입
    ↓
음성·LED를 통한 각성 유도
    ↓
운전자 상태 재관찰
    ├─ 회복 → MONITORING 복귀
    └─ 미회복 → 다음 개입 단계
                    ↓
               휴게소 안내
                    ↓
               필요 시 긴급 연락
```

사용자는 개입 과정과 별개로 인형과 자유 대화를 할 수 있으며, 대화에는 현재 졸음 상태와 개입 맥락이 함께 전달됩니다.

---

## 2. 핵심 설계 원칙

### 2.1 안전 판단은 Edge에 남긴다

차량의 핵심 안전 기능이 외부 네트워크나 GPU 서버의 가용성에 종속되어서는 안 된다고 판단했습니다.

따라서 Jetson Orin Nano는 다음 기능을 직접 수행합니다.

- 카메라 입력 및 얼굴 랜드마크 추출
- 개인별 캘리브레이션
- 졸음 징후 판정
- 시간 구간 기반 상태 평가
- 개입 상태머신 및 단계 상승/회복 판단
- 1차 로컬 경고 및 서버 장애 시 로컬 경고 fallback
- Pico 스피커/LED 제어
- Android HMI용 로컬 UI 및 WebSocket 이벤트 제공

외부망이 끊겨도 **졸음 감지 → 판단 → 로컬 경고 → 인형 출력**은 계속 동작합니다.

---

### 2.2 연산 집약적인 Voice AI는 GPU Server로 분리한다

모든 모델을 Edge에서 처리하면 통신 자체는 제거할 수 있지만, 차량용 Edge는 저전력·열·메모리 대역폭·연산량 제약이 큽니다.

ILONA의 음성 경로는 다음 세 모델을 연속으로 실행합니다.

```text
Speech
  ↓
STT
  ↓
LLM
  ↓
TTS
  ↓
First Audio
```

실제 구간별 지연 측정 결과, 전체 응답시간에서 네트워크 전송보다 **STT·LLM·TTS inference가 차지하는 비중이 더 컸습니다.**

따라서 다음 조건을 기준으로 외부 GPU inference 구조를 선택했습니다.

```text
추가되는 Network Latency
        <
GPU Server를 사용해 줄어드는 Inference Latency
```

현재 PoC의 GPU Server는 RTX 4070 Laptop 8GB로 구현되어 있지만, 논리적으로는 차량과 분리된 **GPU Inference Server** 역할입니다.

현재 구현은 `ILONA_MAX_CONCURRENT_REQUESTS=1`인 단일 GPU PoC로 요청을 순차 처리합니다. 향후 A100/H100/L40S 등의 서버급 GPU, batching, 다중 worker 또는 GPU cluster로 교체하면 **단일 요청 latency뿐 아니라 다수 차량의 동시 처리 throughput까지 확장할 수 있는 경계**를 미리 분리해 두었습니다.

> 서버급 GPU가 현재 구현에서 이미 다중 차량을 병렬 처리한다는 의미는 아닙니다. 현재 PoC는 단일 동시 요청 기준이며, 향후 serving 인프라 확장을 위한 구조적 분리입니다.

---

### 2.3 스마트폰은 차량용 주변장치의 PoC 대체 장치다

실제 차량 시스템에서는 별도의 다음 장치가 필요합니다.

- GNSS/GPS Module
- LTE/5G Modem / TCU
- SIM / Cellular Network
- HMI Display
- Touch Interface
- Navigation Integration

PoC에서 이 하드웨어를 각각 구축하는 대신 Android Smartphone을 사용했습니다.

| PoC | 제품화 시 대응 |
|---|---|
| Smartphone GPS | GNSS Module |
| Smartphone Hotspot / Cellular | LTE·5G TCU / Modem |
| Smartphone Display | Vehicle HMI |
| Android Intent | Navigation / Telephony Integration |

즉 스마트폰은 단순 화면이 아니라 **GPS + Cellular Connectivity + HMI + Navigation Interface를 합친 PoC 장치**입니다.

폰이 핫스팟을 제공하고 Orin이 해당 네트워크에 연결되기 때문에 Edge의 IP는 매번 달라질 수 있습니다. 앱은 이전 IP 캐시와 동일 서브넷 탐색을 통해 Orin을 자동으로 찾고, Edge는 현재 IP가 포함되도록 HTTPS 인증서를 갱신합니다.

---

### 2.4 EC2는 Public AI Gateway이자 휴게소 Backend다

AWS EC2는 두 가지 독립적인 역할을 수행합니다.

#### A. Rest Area Backend

```text
App GPS
   ↓ 1Hz
Edge
   ↓ HTTP :8080
EC2 Spring Boot
   ├─ PostgreSQL + PostGIS
   └─ Kakao Mobility Routing
```

스마트폰이 제공한 GPS를 Edge가 중계하고, EC2는 최근 위치와 진행 방향을 바탕으로 휴게소 후보를 계산합니다.

- PostgreSQL + PostGIS: 휴게소 위치 데이터 및 공간 검색
- 한국도로공사 OpenOASIS: 휴게소 데이터 적재
- Kakao Mobility: 실제 도로 거리 및 ETA 계산

#### B. Public AI Gateway

GPU 서버는 사설망/NAT 뒤에 있어 외부 차량 Edge가 직접 접근하기 어렵습니다.

```text
Jetson Orin
    │
    │ WSS :8989
    ▼
AWS EC2
Apache TLS Reverse Proxy
    │
    ▼
127.0.0.1:8988
    │
    │ Reverse SSH Tunnel
    ▼
GPU Server 127.0.0.1:8000
```

GPU 서버가 EC2 SSH 22번으로 **outbound reverse SSH tunnel**을 생성하고, EC2의 Apache가 외부 WSS 요청을 해당 터널로 전달합니다.

이 구조를 통해:

- 차량은 고정된 Public Endpoint만 알면 됨
- GPU 서버의 실제 사설 IP/네트워크 위치를 숨길 수 있음
- GPU 서버가 다른 Wi-Fi/네트워크로 이동해도 터널만 다시 연결하면 됨
- EC2의 8988과 DB 5432는 외부에 공개하지 않음

PoC에서는 Reverse SSH를 사용하지만, 제품화 단계에서는 Load Balancer, API Gateway, Private Network, GPU Serving Cluster 등으로 대체 가능한 역할입니다.

---

### 2.5 물리 출력은 별도 MCU로 분리한다

Raspberry Pi Pico는 Edge의 판단 결과를 실제 인형의 물리 출력으로 전달합니다.

```text
Jetson Orin
    │ USB CDC
    ▼
Raspberry Pi Pico
    │ I2S
    ▼
MAX98357A
    ▼
3W / 8Ω Speaker
```

Pico는 스피커와 LED만 담당하고, **어떤 음성이 경고인지 일반 대화인지는 Orin이 결정**합니다.

| 상태 | LED |
|---|---|
| 대기 | OFF |
| 일반 대화 재생 | ON |
| 졸음 경고/개입 재생 | 빠른 점멸 |
| 재생 종료 / STOP | OFF |

이 구조는 향후 진동, 모터 등 물리적 actuator를 추가할 때에도 Edge의 고수준 판단과 MCU의 저수준 I/O를 분리할 수 있도록 합니다.

---

## 3. 전체 시스템 아키텍처

```text
                                      ┌──────────────────────┐
                                      │       Driver         │
                                      └──────────┬───────────┘
                                                 │
                                                 ▼
                                      Logitech Brio 100
                                      Camera + Microphone
                                                 │
                                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Jetson Orin Nano — EDGE                            │
│                                                                             │
│  MediaPipe FaceLandmarker                                                   │
│        ↓                                                                    │
│  Personalized Calibration                                                   │
│        ↓                                                                    │
│  Rule-based Drowsiness Detection                                            │
│        ↓                                                                    │
│  Intervention / Recovery State Machine                                      │
│                                                                             │
│  Safety authority · Local fallback · UI serving · Voice orchestration       │
└───────┬────────────────────┬───────────────────────┬─────────────────────────┘
        │                    │                       │
        │ USB CDC            │ HTTP :8080            │ WSS :8989
        ▼                    ▼                       ▼
┌───────────────┐   ┌────────────────────┐   ┌─────────────────────────────┐
│ Raspberry Pi  │   │ AWS EC2 Backend    │   │ AWS EC2 Public AI Gateway  │
│ Pico          │   │                    │   │                             │
│               │   │ Spring Boot        │   │ Apache TLS Reverse Proxy    │
│ PCM + LED     │   │ PostgreSQL/PostGIS │   │ :8989 → 127.0.0.1:8988     │
└──────┬────────┘   │ Kakao Mobility     │   └──────────────┬──────────────┘
       │ I2S        └────────────────────┘                  │ Reverse SSH
       ▼                                                    ▼
┌───────────────┐                                ┌──────────────────────────┐
│ MAX98357A     │                                │ GPU Inference Server     │
│ Speaker + LED │                                │ RTX 4070 Laptop 8GB     │
└───────────────┘                                │                          │
                                                 │ faster-whisper large-v3 │
                                                 │ Kanana 2 1.3B + LoRA    │
                                                 │ GPT-SoVITS v2           │
                                                 └──────────────────────────┘


┌─────────────────────────────────────────────────────────────────────────────┐
│ Android Smartphone — PoC HMI / Connectivity                               │
│                                                                             │
│ WebView UI · Foreground Service · GPS · Cellular Hotspot                    │
│ Navigation Intent · Emergency Call · Edge Discovery                         │
│                                                                             │
│ App ↔ Edge : HTTPS 8443 / WSS /ws/orin                                     │
│ GPS → Edge : 1Hz                                                            │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 4. 주요 Component

| Component | 역할 | 주요 기술 |
|---|---|---|
| **Edge** | 졸음 감지, 상태 판단, 개입 orchestration, local fallback | Jetson Orin Nano, Python 3.10, MediaPipe, FastAPI, uvicorn |
| **Voice-Server** | STT → LLM → TTS 실시간 음성 AI | RTX 4070, faster-whisper, Kanana 2 1.3B, LoRA, GPT-SoVITS |
| **EC2 Backend** | GPS 기반 휴게소 추천 | Java 21, Spring Boot 4, PostgreSQL 17, PostGIS 3.5 |
| **EC2 Gateway** | 외부 Edge ↔ 사설 GPU Server 연결 | Apache 2.4, TLS, Reverse Proxy, Reverse SSH |
| **App** | HMI, GPS, 지도/전화, Edge 연결 | Android, Java 11, WebView, OkHttp, Foreground Service |
| **MCU** | 인형 스피커/LED 물리 출력 | Raspberry Pi Pico, MicroPython, USB CDC, I2S, MAX98357A |

---

## 5. Driver Monitoring

현재 실제 서빙 경로는 **MediaPipe FaceLandmarker + rule-based 졸음 판정**입니다.

저장소에 `drowsy_gru.onnx`가 포함되어 있지만 현재 서비스 경로의 최종 판단기는 rule-based 로직입니다.

주요 특징:

- 개인별 캘리브레이션
- EAR와 머리 각도의 관계를 고려한 기준 보정
- 좌·우 눈 개별 측정
- 눈 감김 지속시간
- PERCLOS
- 하품
- head drop / nodding
- 전방 주시 이탈
- 얼굴 미검출과 졸음을 분리
- 가림 및 신뢰 불가 구간 처리
- 히스테리시스를 통한 상태 흔들림 억제

최초 졸음 trigger 이후에는 단순 누적치만 보지 않고, **각 개입이 실제로 끝난 뒤 새로 수집한 독립 4초 구간**으로 다음 단계를 결정합니다.

```text
경고 재생 완료
      ↓
새로운 4초 관찰
      ↓
DROWSY / CLEAR / UNCERTAIN
      ├─ DROWSY → 다음 개입
      ├─ CLEAR × 3 → 회복
      └─ UNCERTAIN → 추가 판단
```

이전 졸음 이력이 계속 남아 정상 운전자에게 경고가 누적되는 문제를 줄이기 위한 구조입니다.

---

## 6. Intervention Flow

### 6.1 Calibration

앱 실행 후 개인별 기준을 먼저 수집합니다.

```text
CALIBRATING
    ↓
기준 수집 완료
    ↓
MONITORING
```

캘리브레이션 완료 전에는 Android 앱이 Edge 개입 이벤트를 처리하지 않습니다.

### 6.2 Monitoring

```text
Camera
  ↓
Face Landmark
  ↓
Drowsiness Evidence
  ↓
MONITORING
```

스마트폰은 백그라운드 Foreground Service에서 GPS를 1Hz로 Edge에 전달합니다.

### 6.3 단계적 개입

```text
INITIAL_ALERT
      ↓ 미회복
DIRECT_REMINDER
      ↓ 미회복
STRONG_REST_RECOMMENDATION
      ↓ 미회복
REST_STOP_GUIDANCE
      ↓ 미회복
EMERGENCY CONTACT
```

현재 정책의 핵심:

- **1차 경고**: Edge 로컬 캐시 WAV로 즉시 재생
- **2차 이상**: GPU Voice Server에서 상황에 맞는 문장/TTS 생성
- Voice Server 장애 시 Edge 로컬 fallback 유지
- 개입 음성이 끝난 후부터 다음 관찰 구간 시작
- CLEAR 구간이 3회 연속 확인되면 회복으로 판정

### 6.4 Recovery

```text
CLEAR window × 3
      ↓
Management Session 종료
      ↓
Intervention level 초기화
      ↓
MONITORING
```

회복 후 새롭게 졸음이 감지되면 다시 1차 개입부터 시작합니다.

---

## 7. 실시간 대화

사용자는 인형과 자유롭게 대화할 수 있습니다.

```text
Driver Voice
    ↓
Orin microphone capture
    ↓
Wake word / VAD
    ↓
20ms PCM Streaming
    ↓
EC2 Public AI Gateway
    ↓
GPU Voice Server
    ↓
STT → LLM → TTS
    ↓
PCM Streaming
    ↓
Orin
    ↓
Pico
    ↓
Doll Speaker
```

### Streaming protocol

현재 실시간 음성 경로는 `/ws/voice-stream`을 사용합니다.

입력:

- 16 kHz
- mono
- signed PCM16 little-endian
- 20ms frames
- soft endpoint 100ms
- hard endpoint 총 600ms
- 발화 중 accumulated snapshot 기반 speculative STT

출력:

- TTS PCM을 완성 WAV까지 기다리지 않고 청크 단위로 반환
- Edge가 받은 PCM을 Pico로 전달해 생성 중 재생 시작

LLM에는 현재 졸음 단계, 이전 단계, 개입 횟수, 대화 모드 등의 driving context가 현재 턴에만 주입됩니다.

---

## 8. Voice AI Stack

### STT

- **faster-whisper large-v3**
- CTranslate2
- CUDA
- `int8_float16`

### LLM

- **Kanana 2 1.3B Instruct**
- 프로젝트용 LoRA 학습
- 서빙 시 LoRA 병합 모델 사용
- 운전자 안전 대화용 persona/context 적용

### TTS

- **GPT-SoVITS v2**
- 프로젝트 학습 화자 프로필 `child_6849`
- PCM Streaming
- 개입 문구 사전 캐시
- 고정 문구와 실시간 대화 경로 분리

---

## 9. End-to-End Latency Optimization

ILONA는 단순히 빠른 모델 하나를 선택하는 대신 **발화 종료부터 실제 첫 소리가 나오기까지의 전체 경로를 구간별로 계측**했습니다.

측정 기준:

> **마지막 유성 프레임 → 첫 재생 시작**

### 주요 실측

| 단계 | 측정 결과 | 핵심 변경 |
|---|---:|---|
| 초기 E2E baseline | **10.23s** | 성능 고려 없이 전체 경로 우선 연결 |
| 입력 Streaming 효과 | **−358.9ms 평균** | 사용자 발화 중 STT 선행 처리 |
| 출력 Streaming 적용 | **3.43s 평균** | TTS PCM 청크 즉시 전달 |
| HTTPS Secure Context 확보 | **2.83s 평균** | 모바일 streaming 병목 제거 |
| 대화 최적화 | **2.25s 평균** | 경로 분리·서버 최적화 |
| 경고 경로 | **1.27s 평균** | 유한 경고 문구 캐시 |
| 1차 로컬 개입 | **85ms** | 서버 왕복 없는 Edge cache |
| Pico 출력 이관 비용 | **+3.4ms** | 폰 대신 인형 스피커로 출력 |

Baseline 대비 실제 대화 첫 응답은 약 **10.23s → 2.25s**까지 단축했습니다.

### 왜 GPU Server인가

EC2 외부망 경유 전환 후 구간 측정에서 추가 네트워크 비용은 약 **200ms 수준**이었고, 평상시 전체 지연의 주 병목은 여전히 AI inference였습니다.

즉 현재 구조의 판단은 다음과 같습니다.

```text
수십~수백 ms 수준의 Network Cost를 추가
                    ↓
초 단위 STT·LLM·TTS Compute를 더 강한 GPU에서 처리
                    ↓
전체 E2E Latency 감소
```

현재 남은 주요 병목은 TTS의 **첫 오디오 바이트 생성 시간**입니다.

---

## 10. Rest Area Guidance

휴게소 추천은 스마트폰 GPS, Edge, EC2가 함께 동작합니다.

```text
Android GPS (1Hz)
      ↓
Jetson Orin
      ↓
POST /api/v1/driving/location
      ↓
EC2 Spring Boot
      ↓
최근 GPS Buffer
      ↓
주행 속도 / Bearing 계산
      ↓
PostGIS 후보 탐색
      ↓
Kakao Mobility Route
      ↓
도로 거리 / ETA
      ↓
추천 결과
```

휴게소 안내 단계에서는 Edge가 추천 휴게소 이름과 ETA를 음성 맥락에 포함할 수 있습니다.

중요한 UX 순서:

```text
휴게소 안내 음성 재생
        ↓
인형의 발화 완료
        ↓
Edge가 guidance event 발행
        ↓
Android가 Navigation Intent 실행
```

음성이 끝나기 전에 지도 앱으로 전환되어 문장이 잘리는 문제를 막기 위해 Edge가 순서를 보장합니다.

---

## 11. Android HMI

Android 앱은 사용자가 직접 URL을 입력하는 일반 웹 서비스가 아닙니다.

```text
사용자 진입점 = Android App
```

앱은 Orin이 제공하는 Web UI를 WebView로 표시하고, 네이티브 기능이 필요한 부분만 Android에서 처리합니다.

주요 기능:

- WebView UI
- Foreground Monitoring Service
- Edge WebSocket event 수신
- GPS 수집 및 1Hz 전달
- Navigation Intent
- Emergency Call / Dial Intent
- Full-screen wake-up
- Local CA 기반 HTTPS 신뢰
- Orin 자동 탐색

### 동적 Edge 탐색

폰 핫스팟으로 생성되는 로컬 네트워크에서 Orin의 IP는 고정되지 않습니다.

앱은:

1. 이전에 성공한 Orin IP 캐시 확인
2. 실패하면 현재 서브넷의 `:8443` 후보 탐색
3. `/api/orin/pico`로 실제 Orin인지 검증
4. 성공한 주소 캐시
5. `https://<Orin IP>:8443/` 로 WebView 연결

순서로 동작합니다.

mDNS의 `orin.local`은 보조적인 fallback/관리 편의 수단이며, 앱의 주 탐색 방식은 **캐시 IP + 서브넷 스캔**입니다.

### 실제 Android 빌드 기준

- Language: Java
- Java source/target: 11
- Compile SDK: 36
- Target SDK: 36
- Min SDK: 31
- Android Gradle Plugin: 9.3.1
- Gradle Wrapper: 9.5.0
- OkHttp: 4.12.0

상세 빌드/배포는 `exec/App/` 포팅 매뉴얼을 참고합니다.

---

## 12. MCU / Doll Audio

```text
Orin
  │ USB CDC
  ▼
Pico
  │ I2S
  ▼
MAX98357A
  ▼
3W / 8Ω Speaker
```

### Hardware

- Raspberry Pi Pico (RP2040)
- MAX98357A I2S Class-D amplifier
- 3W / 8Ω speaker
- LED × 2
- 220Ω current limiting resistor × 2

### Protocol

```text
Magic "AUD0" | Command | Payload Length | Payload
```

주요 명령:

- PING
- PLAY_START
- PCM_CHUNK
- PLAY_END
- STOP
- SET_VOLUME

`PLAY_START`에는 선택적으로 `led_mode`가 포함됩니다.

```text
0 = OFF
1 = Normal conversation
2 = Drowsiness warning
```

LED는 PLAY_START를 받자마자 켜지지 않고 **첫 PCM이 실제 I2S로 들어가는 순간**부터 동작합니다.

---

## 13. Failure / Degraded Mode

ILONA는 외부 서비스 장애 시 모든 기능이 같이 죽지 않도록 기능을 분리했습니다.

| 기능 | 인터넷 필요 | 장애 시 |
|---|---|---|
| 졸음 감지/판정 | X | Orin 단독 지속 |
| 상태머신 | X | 지속 |
| 1차/로컬 경고 | X | 지속 |
| Pico 스피커/LED | X | 지속 |
| Android 로컬 HMI | X* | 동일 핫스팟 연결 시 지속 |
| 자유 대화 | O | Voice Server 없으면 사용 불가 |
| 휴게소 추천 | O | EC2/외부 API 없으면 사용 불가 |
| 지도 길안내 | O | 지도 앱/데이터망 필요 |

> 핵심 안전 기능인 **감지 → 판단 → 경고**는 외부 GPU 서버가 없어도 동작합니다.

---

## 14. PoC → Product Mapping

ILONA는 양산 차량 장비 전체를 구현하는 프로젝트가 아니라, 서비스의 핵심 시스템 구조를 검증하는 PoC입니다.

| 현재 PoC | 제품화 시 역할 |
|---|---|
| Jetson Orin Nano | Automotive Edge Computer |
| RTX 4070 Laptop | GPU Inference Server / Cluster |
| EC2 Apache + Reverse SSH | Public Ingress / Load Balancer / API Gateway |
| EC2 Spring Boot + PostGIS | Location / Rest Recommendation Backend |
| Android Smartphone | GNSS + TCU + Vehicle HMI |
| Raspberry Pi Pico | Vehicle MCU |
| MAX98357A + Speaker | Vehicle Warning Audio / Actuator |

제품화 단계에서는 물리 장치는 달라질 수 있지만, **Safety Edge / Compute Server / Public Gateway / HMI / MCU**의 논리적 경계는 유지할 수 있도록 설계했습니다.

---

## 15. 기술 스택

### Edge

- NVIDIA Jetson Orin Nano
- Ubuntu 22.04 / JetPack 6
- Python 3.10
- MediaPipe FaceLandmarker
- OpenCV
- FastAPI / uvicorn
- openWakeWord
- Silero VAD
- WebSocket / HTTPS
- systemd / udev / NetworkManager

### Voice AI

- Windows 11
- Python 3.10.11
- RTX 4070 Laptop 8GB
- PyTorch 2.6 + CUDA 12.4
- faster-whisper 1.2.1
- CTranslate2 4.8.1
- Kanana 2 1.3B Instruct
- LoRA / PEFT
- GPT-SoVITS v2
- FastAPI / uvicorn
- WebSocket Streaming

### Backend / Infrastructure

- AWS EC2
- Java 21
- Spring Boot 4
- Spring MVC
- MyBatis
- PostgreSQL 17
- PostGIS 3.5
- Flyway
- Docker / Docker Compose
- Apache HTTP Server 2.4
- OpenSSH Reverse Tunnel

### Android

- Java 11
- Android SDK 36
- WebView
- OkHttp
- Foreground Service
- Android Intent

### MCU

- Raspberry Pi Pico / RP2040
- MicroPython
- USB CDC
- I2S
- MAX98357A

---

## 16. Repository Structure

```text
/
├── App/                 Android HMI Application
│
├── Edge/                Jetson Orin Edge Runtime
│   ├── drowsy/          DMS + State Machine + Runtime
│   ├── edge2server/     Wake word / VAD / Voice streaming client
│   ├── frontend/        Edge-served phone UI build
│   └── ops/             Runtime / demo operation scripts
│
├── MCU/                 Raspberry Pi Pico firmware
│   ├── main.py
│   └── README.md
│
├── Voice-Server/        STT / LLM / TTS GPU Inference Server
│
├── backend/             EC2 Rest Area Recommendation Backend
│
└── exec/                Build / Porting / Demo Documentation
    ├── README.md
    ├── 00_시스템_개요.md
    ├── 01_통합_시연_시나리오.md
    ├── 02_통합_외부_서비스.md
    ├── App/
    ├── EC2/
    ├── Edge/
    ├── MCU/
    └── Voice-Server/
```

---

## 17. 실행 순서

전체 서비스는 파트 간 의존성이 있으므로 다음 순서를 권장합니다.

```text
1. EC2
   ├─ Spring Boot / PostGIS
   └─ Apache Gateway
          ↓
2. Voice Server
   ├─ STT / LLM / TTS 모델 로드
   ├─ /ready 확인
   └─ Reverse SSH Tunnel 연결
          ↓
3. Android Phone
   └─ Hotspot 활성화
          ↓
4. Jetson Orin
   ├─ 현재 네트워크 IP 획득
   ├─ TLS certificate SAN 갱신
   └─ runtime 자동 기동
          ↓
5. Android App
   ├─ Orin 자동 탐색
   ├─ 권한 승인
   └─ Calibration 완료
```

상세 실행 명령은 `exec/README.md` 및 각 파트별 포팅 매뉴얼을 참고합니다.

---

## 18. 주요 Service Endpoint

사람이 직접 URL을 입력해 사용하는 서비스는 Android App입니다.

기계 간 주요 endpoint:

| 용도 | Endpoint |
|---|---|
| Edge Local Status | `http://<ORIN_IP>:8000/api/orin/status` |
| App → Edge UI | `https://<ORIN_IP>:8443/` |
| App ↔ Edge Event | `wss://<ORIN_IP>:8443/ws/orin` |
| Rest Area Backend | `http://<EC2_HOST>:8080` |
| Voice AI Public Gateway | `wss://<EC2_HOST>:8989/ws/voice-stream` |
| Voice Server Local | `http://127.0.0.1:8000` |
| Reverse Tunnel Endpoint | EC2 `127.0.0.1:8988` |

`8988`과 PostgreSQL `5432`는 public endpoint가 아닙니다.

---

## 19. External Services

| 서비스 | 용도 | Runtime 의존 |
|---|---|---|
| 한국도로공사 OpenOASIS | 휴게소 DB 적재 | X |
| Kakao Mobility | 도로 거리 / ETA | O |
| Hugging Face | STT/LLM 모델 자산 다운로드 | X |
| AI Hub | 음성 화자 학습 원천 데이터 | X |
| GPT-SoVITS | TTS 엔진 | 로컬 실행 |
| AWS EC2 | Backend + Public AI Gateway | O |
| Naver Map / Kakao Navi | Android Navigation Intent | O |
| NTP | Orin 시간 동기화 | O* |

NTP는 Orin의 RTC 제약으로 인해 HTTPS 인증서와 시간 기반 상태에 영향을 줄 수 있으므로 기동 과정에서 중요합니다.

---

## 20. Security / Deployment Notes

- 저장소에 API Key, DB password, TLS private key를 포함하지 않습니다.
- App ↔ Edge HTTPS는 프로젝트 전용 Local CA를 사용합니다.
- App에 번들된 CA와 Edge가 사용하는 CA가 동일해야 합니다.
- Edge IP가 바뀌면 서버 인증서 SAN을 현재 주소 기준으로 재발급합니다.
- Voice Gateway의 EC2 `8988`은 loopback에만 bind하고 외부 공개하지 않습니다.
- PostgreSQL `5432`도 Docker 내부망에만 둡니다.
- 현재 GPS API `:8080`은 PoC 단계의 plain HTTP / 별도 application auth 없음이므로 Security Group source 제한이 필요합니다.
- Reverse SSH는 PoC의 NAT traversal 방식이며 제품 환경에서는 managed gateway/private networking으로 대체할 수 있습니다.

---

## 21. Current Limitations & Next Step

현재 PoC에서 명확히 남아 있는 확장 과제:

- Voice Server 동시 요청 수는 현재 1
- 다중 차량 서비스 시 GPU serving scheduler / batching / scale-out 필요
- Reverse SSH는 단일 GPU 서버 PoC에 적합하지만 대규모 운영 구조는 아님
- Rest Area Backend의 GPS session은 현재 단일 주행 세션 기준
- GPU inference에서 현재 가장 큰 지연 병목은 TTS first-byte
- 차량 양산 환경에서는 Smartphone 역할을 GNSS/TCU/HMI로 교체 필요

이 제약은 현재 PoC가 검증하려는 범위를 명확히 하고, 다음 확장 지점을 정의하기 위해 문서화합니다.

---

## 22. Documentation

전체 재현 및 시연 문서는 `exec/`에서 시작합니다.

1. `exec/README.md` — 전체 포팅 문서 안내
2. `exec/00_시스템_개요.md` — 파트 경계와 의존성
3. `exec/01_통합_시연_시나리오.md` — 상태 기준 시연 흐름
4. `exec/02_통합_외부_서비스.md` — 외부 서비스/키/런타임 의존
5. 각 파트별 `exec/<PART>/` — 실제 빌드·배포·검증 방법

---

## 23. Project Goal

ILONA의 목표는 하나의 AI 모델 성능을 보여주는 데 있지 않습니다.

```text
Vision AI
   +
Edge Computing
   +
Safety State Machine
   +
Real-time Voice AI
   +
GPU Inference
   +
Network Infrastructure
   +
Location Backend
   +
Embedded MCU
   +
Mobile HMI
```

를 실제 End-to-End 시스템으로 연결하여,

> **운전자의 상태를 감지하고, 상황에 맞게 개입하고, 운전자의 반응을 다시 확인하여 다음 행동을 결정하는 운전자 안전 보조 시스템**

을 구현하는 것이 프로젝트의 핵심입니다.
