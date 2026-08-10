# Voice Server — 포팅 매뉴얼

일오나(ILONA) 졸음운전 방지 음성 AI의 **서버 구성요소** 문서다.
STT · LLM · TTS를 단일 GPU에 상주시키고 WebSocket으로 엣지(Jetson Orin)와 통신한다.

전체 시스템은 세 부분으로 나뉜다. 이 폴더는 그중 **Voice Server**만 다룬다.

```
Jetson Orin (Edge)  ──wss──▶  EC2 (Apache 리버스 프록시)  ──역 SSH 터널──▶  Voice Server
    카메라·마이크                  TLS 종단·공인 진입점                     STT·LLM·TTS (GPU)
```

## 문서 목록

| 파일 | 내용 |
|---|---|
| [01_빌드_및_배포.md](01_빌드_및_배포.md) | 클론부터 기동까지. 버전·환경변수·함정 |
| [02_외부_서비스.md](02_외부_서비스.md) | AI Hub, Hugging Face 등 가입·다운로드 **+ 학습 산출물 묶음(2.7GB)** |
| [03_시연_시나리오.md](03_시연_시나리오.md) | 시연 순서와 서버 쪽 확인 지점 |
| [config/env.example](config/env.example) | 환경변수 템플릿 (실제 `.env`의 원본) |
| [config/launch.example.json](config/launch.example.json) | 개발용 실행 설정 |

## 제출 항목 대응

과제 안내 항목별로 이 프로젝트에서 해당하는 것과 아닌 것을 명시한다.

| 요구 항목 | 이 프로젝트 |
|---|---|
| JVM / 웹서버 / WAS 종류·버전 | **해당 없음.** Java 스택이 아니다. Python 3.10 + uvicorn(ASGI) → [01](01_빌드_및_배포.md#런타임-버전) |
| 빌드 환경변수 | `.env` 전체 → [config/env.example](config/env.example) |
| 배포 시 특이사항 | 모델 자산 별도 다운로드, GPU 8GB 필요, 기동 2분 21초 → [01](01_빌드_및_배포.md#배포-시-특이사항) |
| DB 접속 정보 · ERD · 주요 계정 | **해당 없음.** DB를 쓰지 않는다. 상태는 프로세스 메모리(세션 히스토리)에만 있고 영속 저장소가 없다 |
| DB 덤프 최신본 | **해당 없음.** 위와 같은 이유 |
| 외부 서비스 정보 | → [02_외부_서비스.md](02_외부_서비스.md) |
| 시연 시나리오 | → [03_시연_시나리오.md](03_시연_시나리오.md) |

> DB가 없는 이유: 이 서버는 **실시간 음성 왕복만** 담당한다. 운행 기록·사용자 정보는
> 별도 백엔드(팀 내 다른 구성요소)가 관리하고, 이 서버는 그 데이터를 읽거나 쓰지 않는다.

## 소스 위치

소스코드는 이 폴더에 넣지 않는다(과제 안내: "소스코드는 추가로 업로드하지 않아도 됩니다").

```
<팀 저장소>/ilona-voice-ai/          ← Voice Server 소스 루트
```

## 빠른 시작

```bash
cd ilona-voice-ai
powershell -ExecutionPolicy Bypass -File scripts/start-server.ps1
```

기동에 **약 2분 20초**가 걸린다(모델 3종 로드 + 워밍업). `/ready`가 200을 반환하면 준비 완료다.

```bash
curl http://127.0.0.1:8000/ready
```

자세한 절차는 [01_빌드_및_배포.md](01_빌드_및_배포.md)를 볼 것.
