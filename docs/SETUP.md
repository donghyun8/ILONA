# 실행과 문서 탐색

ILONA는 Jetson Edge·음성 GPU 서버·휴게소 백엔드·Android 앱·Pico 펌웨어를 연결하는 프로토타입입니다. 파트별 장치와 모델을 준비한 뒤 통합해야 합니다.

## 읽는 순서

| 순서 | 문서 | 확인할 것 |
| --- | --- | --- |
| 1 | [통합 포팅 매뉴얼](../exec/README.md) | 전체 의존성과 서비스 진입점 |
| 2 | [전체 기술 설명](TECHNICAL_OVERVIEW.md) | 네트워크·파트 경계 |
| 3 | [Edge 시연 시나리오](../exec/Edge/04_demo_scenario.md) | 상태별 동작과 파트 간 계약 |
| 4 | [Edge 배포](../exec/Edge/01_build_and_deploy.md) | Orin 카메라·마이크·서비스 |
| 5 | [음성 서버 포팅](../exec/Voice-Server/README.md) | GPU 모델 자산과 설정 |
| 6 | [휴게소 백엔드 포팅](../exec/EC2/PORTING_MANUAL.md) | Java·DB·외부 API |
| 7 | [MCU 펌웨어](../MCU/README.md) | Pico·I2S·스피커 배선 |

## Edge 확인

Jetson의 가상환경과 의존성을 준비한 뒤 저장소 루트 기준:

```bash
cd Edge/drowsy
source .venv/bin/activate
ILONA_EDGE_VOICE_ROOT=../edge2server \
ILONA_FRONTEND_DIST=../frontend \
  python -m unittest discover -s tests -p "test_*.py"
```

원본 문서에는 424개 테스트의 실행 기록이 있습니다. Pico 계약 테스트까지 실행하려면 `ILONA_PICO_FIRMWARE`를 MCU의 `main.py` 경로로 지정합니다. 개발 환경을 준비하지 않은 PC에서 이 명령만으로 실제 카메라·장치가 재현되는 것은 아닙니다.

## 음성 GPU 서버

`Voice-Server/`에서 `.env.example`을 `.env`로 복사하고 모델·화자 자산 경로를 설정한 뒤 `docker compose up -d`로 기동합니다. STT·Kanana·GPT-SoVITS 가중치는 외부 자산이며 전체 모델이 Git 저장소에 포함돼 있지 않습니다. 프로세스 상태는 `/health`, 모델 준비 상태는 `/ready`로 구분합니다.

## 백엔드와 앱

휴게소 백엔드는 Java 21, Maven Wrapper, PostgreSQL/PostGIS를 사용합니다. Android 앱은 `App/`의 Gradle 프로젝트입니다. 상세 설정은 파트별 포팅 문서를 따릅니다. 기존 배포 주소·계정 설정은 당시 구성 기록이므로 현재 환경의 주소와 자격 정보로 준비해야 합니다.

## 이번 이전에서 확인한 범위

Git 무결성, 원본 19커밋과 참조, 코드 보존, 새 문서 링크, 미디어 디코딩과 원격 반영을 확인했습니다. 실제 차량·Orin·Pico를 연결한 통합 재실행이나 음성 모델 전체 재설치는 하지 않았습니다.

[README](../README.md)
