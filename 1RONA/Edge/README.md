# Edge — Jetson Orin Nano 런타임

ILONA 졸음 운전 감지·개입 시스템의 Edge 파트 소스다.

**빌드·배포 절차는 `exec/Edge/` 를 본다.** 이 문서는 디렉터리 안내다.

---

## 구성

```
Edge/
├── drowsy/          런타임 본체
│   ├── orin_runtime.py       진입점 (감지 루프 + 개입 오케스트레이션)
│   ├── dashboard_server.py   FastAPI 앱 본체
│   ├── src/drowsy/           얼굴 랜드마크 추출 · 졸음 판정
│   ├── src/orin/             개입 사다리 · 대화 · 인형 오디오 · 휴게소 · 위치
│   ├── config/               개입 정책 / 감지 파라미터 YAML
│   ├── models/               MediaPipe 모델 번들
│   ├── assets/               경고 · 시연 음성 WAV
│   ├── scripts/              systemd · udev · 인증서 · NTP 설치
│   ├── tests/                자동화 테스트 424개
│   └── docs/                 설계 · 트러블슈팅 기록 40편
├── edge2server/           음성 캡처 클라이언트 (마이크 → 시동어 → VAD → WS)
├── frontend/   폰 UI 빌드본 (Edge 연동 패치 적용본)
└── ops/                   운영 스크립트 (홈 디렉터리에 배치해 사용)
    ├── start_ilona.sh        기동 스크립트 (환경변수 내장)
    ├── demo_console.sh       시연 제어 콘솔
    ├── START_NORMAL.md       실동작 시작 절차
    └── START_DEMO.md         시연 시작 절차
```

---

## 제출물에 포함하지 않은 것

| | 사유 |
|---|---|
| `certs/` | CA 개인키가 들어 있다. `scripts/setup_https_cert.sh` 로 생성 |
| `.venv/` | `requirements*.txt` 로 재생성 |
| `logs/` | 실행 산출물 |
| Pico 펌웨어 | **MCU 파트로 분리 제출.** Edge 에는 펌웨어로 보내는 쪽(`src/orin/pico_audio.py`, `pico_stream.py`)이 있다 |

---

## 동작 확인

```bash
cd drowsy && source .venv/bin/activate
ILONA_EDGE_VOICE_ROOT=../edge2server \
ILONA_FRONTEND_DIST=../frontend \
  python -m unittest discover -s tests -p "test_*.py"
# -> Ran 424 tests ... OK (skipped=18)
```

**skip 18건은 Pico 펌웨어 계약 테스트**다. 펌웨어가 MCU 파트에 있어서이며,
경로를 주면 실제로 돈다:

```bash
ILONA_PICO_FIRMWARE=<MCU제출물>/main.py python -m unittest discover -s tests -p "test_*.py"
```

테스트는 하드웨어·외부 서버에 닿지 않는다(전부 주입된 가짜 객체). 실물 검증
절차는 `exec/Edge/01_build_and_deploy.md` §8-2 에 있다.
