# Edge (Jetson Orin Nano) — 빌드 및 배포 매뉴얼

ILONA 졸음 운전 감지·개입 시스템의 **Edge 파트**다. GitLab 클론 이후 이 문서만
따라가면 같은 상태를 만들 수 있다.

- 대상 디렉터리: `Edge/`
- 함께 볼 문서: `02_external_services.md`(외부 서비스), `03_db_and_accounts.md`(계정·설정 파일), `04_demo_scenario.md`(시연)

---

## 1. Edge 가 담당하는 것

| | |
|---|---|
| 입력 | USB 웹캠 영상, 웹캠 내장 마이크 |
| 처리 | MediaPipe 얼굴 랜드마크 → 규칙 기반 졸음 판정 → 4단계 개입 사다리 |
| 출력 | 인형 스피커(Pico I2S) 음성, 폰 WebSocket 이벤트(지도·긴급전화), 폰 UI 서빙 |
| 외부 연동 | 음성 서버(대화 LLM/TTS), EC2 백엔드(휴게소 추천), 안드로이드 앱 |

Edge 는 **웹 애플리케이션이 아니라 상시 구동 데몬**이다. FastAPI 로 HTTP/WebSocket
을 열지만 사용자가 브라우저로 접속하는 대상은 폰 앱(WebView)이다.

### 디렉터리 구성

```
Edge/
├── drowsy/          런타임 본체 (감지·개입·API·인형 오디오)
│   ├── orin_runtime.py       진입점
│   ├── dashboard_server.py   FastAPI 앱 본체 (orin_runtime 이 import)
│   ├── src/drowsy/           얼굴 랜드마크·졸음 판정
│   ├── src/orin/             개입 사다리·대화·인형·휴게소·위치
│   ├── config/               설정 YAML 2개
│   ├── models/               MediaPipe 모델 번들
│   ├── assets/               경고·시연 음성 WAV
│   ├── scripts/              systemd·udev·인증서·NTP 설치 스크립트
│   ├── tests/                자동화 테스트 424개
│   └── docs/                 설계·트러블슈팅 기록 40편
├── edge2server/           음성 캡처 클라이언트 (마이크→시동어→VAD→WebSocket)
├── frontend/   폰 UI 빌드본 (런타임이 서빙, 아래 5-5 참고)
└── ops/                   운영 스크립트 (홈 디렉터리에 배치)
```

**Pico 펌웨어는 이 제출물에 없다.** MCU 파트로 분리했다. Edge 에는 펌웨어로
**보내는 쪽**(`src/orin/pico_audio.py`, `pico_stream.py`)이 들어 있다.

---

## 2. 하드웨어 전제

| 부품 | 실측 사용 모델 | 없으면 |
|---|---|---|
| 보드 | Jetson Orin Nano | 필수 |
| 카메라 | Logitech Brio 100 (USB UVC) | 감지 정지. `face_found` 항상 false |
| 마이크 | 위 웹캠 내장 | 대화 정지. 캐시 경고음은 계속 난다 |
| 인형 스피커 | Pico + MAX98357A + 4Ω 스피커 | 선택. 폰 오디오 경로로 되돌아간다 |
| 폰 | 안드로이드 (WebView 앱) | 화면·GPS·지도·통화 없음 |

**전원** — 번들 어댑터(19V) 기본. 휴대 전원 실측: USB-PD 20V/5A 보조배터리에서
전압 변동 32mV(0.6%), 저전압·스로틀 커널 경고 0건, 소비 12~18W. 입력 허용은
9~20V 라 **20V 가 천장**이므로 PD 트리거는 15V 권장. 배럴잭 5.5×2.5mm 중심 +.

**이 보드에는 RTC 배터리가 없다.** 5-1 절을 반드시 거쳐야 한다.

---

## 3. 사용 제품 및 버전

### 3-1. 제출 양식 대응

| 제출 양식 항목 | Edge 해당 여부 |
|---|---|
| JVM | **해당 없음** — Java 미사용 |
| 웹서버(Apache/Nginx) | **해당 없음** — uvicorn 이 직접 서빙. TLS 는 자체 프록시(`scripts/https_tls_proxy.py`) |
| WAS(Tomcat 등) | **해당 없음** — ASGI(uvicorn) 단독 |
| IDE | **빌드에 IDE 불필요** — CLI(`python -m venv` + `pip`)만으로 완결 |
| DB | **해당 없음** — `03_db_and_accounts.md` 참고 |

### 3-2. 실측 환경

| 항목 | 버전 |
|---|---|
| OS | Ubuntu 22.04.5 LTS (aarch64) |
| 커널 | 5.15.148-tegra |
| L4T | R36 (release), REVISION 4.7 — JetPack 6 계열 |
| Python | 3.10.12 (OS 기본) |
| 전원 모드 | nvpmodel 모드 1 (25W) |

### 3-3. 런타임 패키지 (`drowsy/.venv`)

| 패키지 | 실측 버전 | 요구 사양 |
|---|---|---|
| mediapipe | 0.10.14 | `>=0.10.14` |
| opencv-contrib-python | 4.10.0.84 | `opencv-python>=4.9` |
| numpy | 1.26.4 | `>=1.26,<2.0` ← **상한이 중요** |
| fastapi | 0.140.7 | `>=0.111` |
| uvicorn | 0.51.0 | `>=0.30` (standard) |
| starlette | 1.3.1 | (fastapi 종속) |
| pydantic | 2.13.4 | (fastapi 종속) |
| websockets | 15.0.1 | `>=12,<16` |
| PyYAML | 6.0.3 | `>=6.0` |
| sounddevice | — | `>=0.5` |

정확한 재현이 필요하면 `requirements-orin-camera.lock.txt`(45줄, 핀 고정)를 쓴다.

### 3-4. 음성 캡처 패키지 (`edge2server/.venv`)

| 패키지 | 실측 버전 |
|---|---|
| numpy | **2.2.6** |
| openwakeword | 0.6.0 |
| onnxruntime | 1.23.2 |
| sounddevice | 0.5.5 |
| scipy | 1.15.3 |

**venv 를 두 개로 나눈 이유가 여기 있다.** 런타임은 MediaPipe 때문에 numpy 1.x
가 필요하고(`<2.0`), 음성 캡처는 openwakeword/onnxruntime 계열에서 numpy 2.x 를
쓴다. 한 venv 에 합치면 둘 중 하나가 깨진다.

GPU/CUDA/torch 는 쓰지 않는다. MediaPipe 는 TFLite XNNPACK **CPU** 로 돈다.

---

## 4. 빌드

### 4-1. OS 패키지

```bash
sudo apt update
sudo apt install -y python3-venv python3-dev build-essential \
                    v4l-utils libgl1 libglib2.0-0 \
                    avahi-daemon openssl curl jq
```

### 4-2. 사용자 그룹

```bash
sudo usermod -aG video,audio,plugdev,i2c $USER
# 그룹 추가는 완전 재로그인 후 적용된다
```

`video` = `/dev/video*` 카메라, `audio` = `/dev/pico_audio`(인형).

### 4-2-1. mDNS 광고 등록 (선택)

`orin.local` 이름으로 Orin 을 찾을 수 있게 한다. **앱 동작에는 필요 없다** —
앱은 캐시 IP → 서브넷 스캔으로 찾는다(mDNS 를 쓰지 않는다). 사람이 SSH 나
브라우저로 접근할 때의 편의용이다.

```bash
sudo cp scripts/avahi-ilona.service /etc/avahi/services/ilona.service
sudo systemctl reload avahi-daemon
avahi-browse -at 2>/dev/null | grep -i ilona    # 확인
```

폰에서 `.local` 해석이 실패한 이력도 있어(`docs/32`), 앱은 IP 기반 탐색을 쓴다.

### 4-3. venv 두 개

```bash
cd Edge/drowsy
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-orin-camera.txt
deactivate

cd ../edge2server
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
deactivate
```

`edge2server/requirements.txt` 는 **의도적으로 버전을 고정하지 않았다** — 젠슨
(arm64)에서 받을 수 있는 wheel 이 시기마다 다르기 때문이다.

### 4-4. 모델 파일

`drowsy/models/` 에 포함돼 있다. 별도 다운로드가 없다.

| 파일 | 크기 | 용도 |
|---|---|---|
| `mediapipe/face_landmarker.task` | 3.6M | **서빙 경로 필수** |
| `mediapipe/hand_landmarker.task` | 7.5M | 래퍼 클래스만 존재, 서빙 경로 미사용 |
| `drowsy_gru.onnx` | 162K | 팀 제공 학습 산출물. 서빙은 규칙 기반(`src/drowsy/rule_based.py`) |

---

## 5. 배포 전 필수 설정

이 절을 건너뛰면 빌드가 성공해도 동작하지 않는다.

### 5-1. 시계 — 인증서보다 먼저

RTC 배터리가 없어 부팅하면 시계가 과거로 간다. 그러면 HTTPS 인증서가
`not yet valid` 로 거부되고(폰이 못 붙는다), GPS 타임스탬프가 과거라 EC2 가
휴게소 추천을 `stale` 로 버린다.

```bash
sudo bash scripts/fix_ntp_once.sh
timedatectl show -p NTPSynchronized --value    # yes 여야 한다
```

스크립트는 응답하는 NTP 서버를 실제로 찔러 보고 살아 있는 것만
`/etc/systemd/timesyncd.conf.d/zz-ilona-ntp.conf` 에 기록한다. **`zz-` 접두어가
중요하다** — systemd 드롭인은 사전순으로 읽히고 나중 것이 이기므로, NVIDIA 기본
설정(`nv-fallback-ntp.conf`)보다 뒤에 와야 한다.

### 5-2. udev — Pico 고정 경로

`/dev/ttyACM0` 번호는 재연결 순서마다 바뀐다.

```bash
sudo cp scripts/99-pico-audio.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --action=add --subsystem-match=tty
ls -l /dev/pico_audio     # ttyACM0 로 가는 심볼릭 링크
```

**`--action=add` 를 빼면 규칙이 맞아도 링크가 안 생긴다** — 기본은 `change`
이벤트인데 `SYMLINK` 은 `add` 에서만 만들어진다.

규칙이 `GROUP="audio"` 인 이유: `TAG+="uaccess"` 만으로는 로컬 seat 세션에만
ACL 이 붙어 **SSH 세션에서 권한이 없었다**(실측).

### 5-3. 카메라 by-id 고정 — 새 머신에서 반드시 변경

`/dev/videoN` 번호는 USB 재연결마다 밀린다(실측: 폰 USB 테더링 착탈 후
`video0`→`video1`).

```bash
ls -l /dev/v4l/by-id/
# usb-046d_Brio_100_2515ZBG0WB88-video-index0
#                   ^^^^^^^^^^^^ 이 시리얼은 기기마다 다르다
```

얻은 경로를 `ILONA_CAMERA_SOURCE` 에 넣는다.

### 5-4. HTTPS 인증서 — 저장소에 없다, 생성해야 한다

`certs/` 는 **의도적으로 제출물에서 제외했다.** CA 비밀키가 들어 있어서다.
배포하면 그 CA 를 설치한 모든 폰에 대해 누구나 임의 도메인 인증서를 만들 수 있다.

```bash
bash scripts/setup_https_cert.sh <Orin의 IP>
```

| 생성 파일 | 권한 | 용도 |
|---|---|---|
| `certs/https/ilona-local-ca.key` | 600 | CA 비밀키. **절대 배포 금지** |
| `certs/https/ilona-local-ca.crt` | 644 | 폰에 설치할 CA (3650일) |
| `certs/https/orin-https.key` | 600 | 서버 비밀키 |
| `certs/https/orin-https.crt` | 644 | 서버 인증서 (365일) |

앱은 이 CA 를 **앱 리소스로 번들**해서 신뢰한다
(`app/src/main/res/raw/ilona_local_ca.crt` + `network_security_config.xml` 의
`<certificates src="@raw/ilona_local_ca" />`). 사용자가 폰 설정에서 CA 를
설치하는 절차는 **없다.**

**대신 CA 를 새로 만들면 APK 를 다시 빌드해야 한다** — 앱 안의 CA 와 Orin 의 CA 가
같아야 한다. 제출물에 `certs/` 가 없으므로 새 머신에서는 이 점을 반드시 확인한다.
서버 인증서만 바뀌는 경우(주소 변경)는 앱과 무관하다.

#### 주소가 바뀔 때

재발급하는 것은 런타임이 아니라 **기동 스크립트**다. `start_ilona.sh` 가 5/6
단계에서 `setup_https_cert.sh` 를 매번 돌려 현재 주소를 SAN 에 넣는다. 그래서
**핫스팟에 붙은 뒤에 기동해야** 그 주소가 인증서에 들어간다.

CA 는 재사용하므로 **폰에 CA 를 다시 설치할 필요가 없다.**

#### NetworkManager 훅 — 이미 떠 있는 상태에서 주소가 바뀔 때 (권장)

위는 기동 시점에만 돈다. 실행 중에 다른 핫스팟으로 옮기면 인증서가 따라가지
않아 폰이 HTTPS 를 거부하고, secure context 가 사라져 **GPS 까지 죽는다.**

```bash
sudo cp scripts/50-ilona-cert-dispatcher /etc/NetworkManager/dispatcher.d/50-ilona-cert
sudo chown root:root /etc/NetworkManager/dispatcher.d/50-ilona-cert
sudo chmod 755      /etc/NetworkManager/dispatcher.d/50-ilona-cert
ls -l /etc/NetworkManager/dispatcher.d/ | grep ilona    # 확인
```

**root 소유 + 755 가 아니면 NetworkManager 가 조용히 무시한다.**

### 5-5. 프론트엔드 dist — 패치본이다

`frontend/` 는 프론트팀 빌드본에 Edge 연동 패치를 적용한 결과다.
`ILONA_PATCH_MANIFEST.json` 에 원본/패치본 sha256 이 기록돼 있다.

| 패치 | 내용 |
|---|---|
| `orin_bridge_and_rest_area_v1` | 백엔드 주소 치환, 모달, 휴게소 문구 |
| `calibration_runtime_sync` | 캘리브레이션 화면 ↔ 런타임 동기 |

프론트팀이 새로 빌드하면 `scripts/patch_frontend_dist.py` 로 다시 패치한다.
**패치 없는 원본을 그대로 두면 폰이 Orin 을 못 찾는다.**

dist 는 영구 경로에 두고 `ILONA_FRONTEND_DIST` 로 지정한다 — 기본값이
`/tmp/irona-dist` 라서 재부팅에 날아간다.

---

## 6. 환경변수

`(★)` = **새 머신에서 반드시 바꿔야 함**
`(실측)` = 계측으로 정한 값. 근거는 `scripts/restart_runtime_with_pico.sh` 주석에 있다

이 목록이 최신인지 확인하려면:

```bash
grep -rhoE '(ILONA|ORIN_CALLBACK)_[A-Z0-9_]+' --include=*.py --include=*.sh \
     --include=*.yaml . /home/orin/edge2server | sort -u | wc -l
```

### 6-0. 설정 파일 위치

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_ORIN_CONFIG` | `config/orin_mvp.yaml` | 개입 정책. **정책 변경은 대부분 이 파일만 고치면 된다** |
| `ILONA_DROWSY_CONFIG` | `config/config.yaml` | 감지 파라미터(EAR 임계, 윈도우 등) |

### 6-1. 경로·주소 — 포팅 시 손대야 하는 것

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_CAMERA_SOURCE` | `0` | **(★)** 카메라. by-id 경로 권장. 시리얼이 기기마다 다르다 |
| `ILONA_FRONTEND_DIST` | `/tmp/irona-dist` | **(★)** 프론트 dist. `/tmp` 는 재부팅에 날아간다 |
| `ILONA_PROJECT_ROOT` | `$HOME/drowsy` | 저장소 경로. 런타임이 아니라 **기동 스크립트**(`start_ilona.sh`, `demo_console.sh`)가 읽는다. 홈 아래 기본 위치를 쓰면 지정할 필요 없다 |
| `ILONA_EDGE_VOICE_ROOT` | `/home/orin/edge2server` | **(★)** 음성 캡처 저장소 경로 |
| `ILONA_PICO_FIRMWARE` | 저장소 내 `firmware/pico/main.py` | Pico 펌웨어 경로. 펌웨어를 MCU 쪽으로 분리했을 때 지정한다. 못 찾으면 펌웨어 계약 테스트만 skip 되고 런타임은 영향 없다 |
| `ILONA_EDGE_VOICE_PYTHON` | (자동 탐색) | edge2server venv 의 python. 자동 탐색 실패 시 지정 |
| `ILONA_EDGE_VOICE_WS_URL` | `ws://70.12.246.33:8000/ws/voice-stream` | **(★)** 음성 서버. 경로를 붙이지 말 것(자동 정규화) |
| `ILONA_EDGE_VOICE_SERVER_URL` | 위와 동일 | **(★)** 같은 값으로 둔다 |
| `ILONA_VOICE_URL` | `''` | 음성 서버 대체 지정 |
| `ILONA_VOICE_WS_URL` | `''` | `config/orin_mvp.yaml` 의 `voice.server_url` 이 읽는다 |
| `ILONA_HTTPS_PUBLIC_HOST` | (인터페이스에서 탐지) | 인증서 SAN 에 넣을 공개 주소 |
| `ILONA_LOCATION_POST_URL` | `http://i15A403.p.ssafy.io:8080/api/v1/driving/location` | **(★)** EC2 |
| `ILONA_REST_RECOMMENDATIONS_URL` | `.../api/v1/driving/recommendations` | **(★)** EC2 |
| `ILONA_LEVEL{1,2,3}_WAV` | `assets/warnings/levelN.wav` | 캐시 경고 음성 |
| `ILONA_URGENT_WAV` | `''` | 긴급 음성(선택) |
| `ILONA_ORIN_HOST` | `0.0.0.0` | 바인드 주소 |
| `ILONA_ORIN_PORT` | `8000` | HTTP 포트 |
| `ILONA_HTTPS_PORT` | `8443` | 폰이 붙는 TLS 포트 |
| `ILONA_HTTPS_ENABLED` | `1` | 0 이면 HTTP 만 |
| `ILONA_HTTPS_CERT_DIR` | `certs/https` | 인증서 위치 |
| `ILONA_HTTPS_CA_CERT` | `certs/https/ilona-local-ca.crt` | CA 경로 |
| `ILONA_HTTPS_EXTRA_HOSTS` | `''` | SAN 추가 (콤마 구분) |
| `ILONA_HTTPS_INCLUDE_HOTSPOT_RANGES` | `1` | 흔한 테더링 대역을 SAN 에 미리 넣는다 |

### 6-2. 인형 스피커

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_PICO_STREAM` | `0` | 1 이면 인형 스피커로 음성 출력. **끄면 폰 오디오로 되돌아간다** |
| `ILONA_PICO_MUTE_PHONE` | `1` | 인형이 재생할 때 폰에 PCM 을 보내지 않는다 |
| `ILONA_PICO_VOLUME` | `1.0` | **(실측)** 0.4 로 고정. 약 −8dB. 인형 몸통에 넣고 청취로 정했다 |
| `ILONA_PICO_DEVICE` | (자동 탐색) | `/dev/pico_audio` 를 먼저 본다 |
| `ILONA_PICO_CHUNK_BYTES` | `1024` | USB CDC 전송 청크 |

0.3 아래로 더 내리면 int16 하위 비트를 버려 양자화 잡음이 생긴다. 그보다는
물리적 감쇠(솜, 직렬 저항)가 음질에 유리하다.

재시작 없이 바꾸기: `curl -X POST "http://127.0.0.1:8000/api/orin/pico/volume?level=0.5"`

### 6-3. 개입 사다리·경고

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_DYNAMIC_INTERVENTION_TIMEOUT_SEC` | `8` | **(실측)** 4 로 고정. 서버 응답 대기 후 캐시 WAV 로 폴백 |
| `ILONA_LEVEL1_ALERT_COOLDOWN_SEC` | `15` | 1차 경고 재발사 최소 간격 |
| `ILONA_LEVEL1_AUDIO_END_MARGIN_SEC` | `1` | 재생 종료 판정 여유 |
| `ILONA_LEVEL1_CANCEL_ON_STATE_CHANGE` | `0` | 1 이면 상태 변화 시 재생 취소 |
| `ILONA_WARNING_EARLY_LISTEN_SEC` | `1.0` | **(실측)** 0 으로 고정. 인형이 마이크 옆에서 말하므로 자기 목소리를 듣는다 |
| `ILONA_WARNING_RETRY_INTERVAL_SEC` | `1` | 전달 실패 재시도 간격 |
| `ILONA_WARNING_RETRY_MAX_SEC` | `30` | 재시도 상한 |
| `ILONA_REST_RECOMMENDATION_INTERVAL_SEC` | `5` | 휴게소 추천 폴링 |
| `ILONA_REST_RECOMMENDATION_TIMEOUT_SEC` | `5` | 추천 요청 타임아웃 |
| `ILONA_REST_AREA_ALLOW_STALE` | `0` | **(실측)** 1. EC2 가 stale 로 준 추천도 쓴다(방향 확인된 것만) |
| `ILONA_DEMO_REST_AREA_NAME` | `안성휴게소` | 시연 큐 6 의 고정 목적지. 앱이 네이버지도 검색어로 쓴다 |
| `ILONA_DEMO_REST_AREA_LAT` | `37.0089` | 고정 목적지 위도 |
| `ILONA_DEMO_REST_AREA_LON` | `127.2364` | 고정 목적지 경도 |
| `ILONA_DEMO_REST_AREA_ETA` | `8` | 고정 목적지 ETA(분) |
| `ILONA_CONVERSATION_AUDIO_TIMEOUT_SEC` | `18` | `reply_start` 후 오디오 도착까지의 상한(2단계 감시). 서버가 시작만 알리고 죽는 경우를 잡는다. 인형 스트림 15초 만료보다 뒤여야 절단을 확인하고 알린다 |
| `ILONA_CONVERSATION_REPLY_TIMEOUT_SEC` | `12` | 대화 턴 커밋 후 서버 `reply_start` 까지의 상한. 넘으면 UI 에 "응답 시간 초과" 표시 + 재청취. 늦은 응답은 취소하지 않는다. 0 이면 끔 |

**8초 기본값의 근거**: 연결이 죽어 있으면 8초를 통째로 기다렸다가 소리가 났다
(실측 2026-08-07 개입 #3 — `llm_result` 는 212ms 에 나왔는데 재생은 8.27초).
캐시 WAV 는 이미 준비돼 있으니 기다릴 이유가 없다. 4초면 정상 응답(실측 1.1초)은
넉넉히 통과한다.

정책 자체(레벨 조건, 관찰 창, 회복 기준)는 `config/orin_mvp.yaml` 의
`intervention_control` 에서 바꾼다. 각 값에 실측 근거를 주석으로 달아뒀다.

### 6-4. 비상 통화 (기본 전부 꺼짐)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_EMERGENCY_CALL_INDEX` | `0` | 몇 번째 개입에서 통화할지. 0 = 비활성 |
| `ILONA_EMERGENCY_CALL_NUMBER` | `''` | 대상 번호. 로그에는 뒷자리만 남는다 |
| `ILONA_EMERGENCY_CALL_LABEL` | `''` | 화면 표시용 이름 |
| `ILONA_EMERGENCY_CALL_MODE` | `dial` | `dial`(다이얼러만 열기) / `call`(바로 발신) |

`dial` 은 안드로이드에서 권한이 필요 없다. `call` 은 `CALL_PHONE` 런타임 권한이
필요하다. 앱 쪽 요구사항은 `docs/32` 참고.

시험: `curl -X POST "http://127.0.0.1:8000/api/orin/debug/emergency-call?number=01012345678"`

### 6-5. 음성 캡처 (edge2server)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_EDGE_VOICE_ENABLED` | `auto` | `1`/`0`/`auto` |
| `ILONA_EDGE_VOICE_STREAMING` | `1` | 0 이면 구 방식(발화 끝난 뒤 일괄 전송) |
| `ILONA_EDGE_VOICE_SERVER_PATH` | `/voice` | 구 라우트. 지금은 안 쓴다 |
| `ILONA_EDGE_VOICE_WS_PATH` | `/ws/voice-stream` | 현 라우트. `WS_URL` 에 경로가 없을 때 붙는다 |
| `ILONA_EDGE_VOICE_DOCKER_IMAGE` | `''` | 캡처를 컨테이너로 돌릴 때만. 비우면 호스트 venv 를 쓴다 |
| `ILONA_VOICE_NO_WAKE` | `0` | 1 이면 시동어 없이 상시 VAD. 시연에서는 0 권장 |
| `ILONA_VOICE_TRANSPORT` | `''` | `stream` 고정 |
| `ILONA_VOICE_PROFILE` | `custom` | 서버 프로필 |
| `ILONA_VOICE_COMMIT_SEQUENCE_MODE` | `''` | `last_frame` 고정 |
| `WS_FRAME_TIMEOUT_S` | `30` | 프레임을 읽기 시작한 뒤 끝까지 받는 예산. 중간에 포기하면 스트림 동기가 깨져 오디오가 영영 안 온다(실측 2026-08-09 20:44) |
| `WS_SEND_TIMEOUT_S` | `15` | WebSocket 송신 상한. 예전엔 수신 데드라인(1초)이 여기 새어 들어와 PCM 전송 중 멀쩡한 세션이 끊겼다(실측 2026-08-09 19:57) |
| `ILONA_VOICE_WS_KEEPALIVE_SEC` | `15` | **(실측)** 유휴 중 죽은 연결 조기 발견. 0 이면 끈다 |
| `ILONA_EDGE_VOICE_CONTROL_FILE` | `''` | 런타임↔캡처 제어 파일. 자동 생성 |
| `ILONA_EDGE_VOICE_CONTROL_TOKEN` | `''` | 제어 토큰. 실행마다 새로 만든다 |
| `ILONA_AUDIO_INPUT_DEVICE` | `''` | 마이크 인덱스 직접 지정 |
| `ILONA_AUDIO_INPUT_MATCH` | `Brio 100,Brio,Webcam,USB Audio,USB` | 이름으로 마이크 탐색 |
| `ILONA_AUDIO_INPUT_SAMPLE_RATE` | `16000` | 캡처 샘플레이트 |
| `ORIN_CALLBACK_BASE` | `''` | 캡처 → 런타임 콜백 주소. 자동 설정 |
| `ORIN_CALLBACK_TOKEN` | `''` | 콜백 토큰. `secrets.token_urlsafe` 로 매번 새로 만든다 |

**keepalive 근거**: TCP 는 상대가 죽어도 내가 쓸 때까지 모른다. 실측 15분에
재연결 10회, 그중 7건이 `server_disconnected_during_utterance` — 유휴 중 죽어
있다가 발화 순간에 발각된 것이다. PING 이 그 구간을 메운다.
`SO_KEEPALIVE`(TCP 층)와 WebSocket PING(앱 층)을 **둘 다** 넣었다. 중간 장비가
TCP keepalive 를 먹는 경우가 있어서다.

### 6-6. 감지·캘리브레이션

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_FACE_DETECTION_CONFIDENCE` | `0.25` | **(실측)** MediaPipe 기본 0.5 는 실내 조명에서 얼굴을 놓쳤다 |
| `ILONA_FACE_TRACKING_CONFIDENCE` | `0.25` | **(실측)** 위와 같은 이유 |
| `ILONA_FACE_ABSENCE_GRACE_SEC` | `3.0` | 얼굴이 사라져도 이 시간은 유지 |
| `ILONA_CALIBRATION_AUTO_READY` | `0` | 1 이면 캘리브레이션을 건너뛴다(디버그용) |
| `ILONA_CALIBRATION_MIN_YAW_RANGE_DEG` | `12` | 좌우 회전 최소 범위 |
| `ILONA_CALIBRATION_MIN_PITCH_RANGE_DEG` | `8` | 상하 최소 범위 |
| `ILONA_CALIBRATION_CIRCULAR_MAX_RETRIES` | `2` | 원형 유도 재시도 |
| `ILONA_POST_CALIBRATION_STABLE_SEC` | `2.0` | 캘리브레이션 후 `stabilizing` 유지 시간 |
| `ILONA_CAMERA_OPEN_RETRY_SEC` | `1.0` | 카메라 열기 실패 시 재시도 간격 (최소 0.5) |
| `ILONA_DRIVER_ROI_ENABLED` | `1` | 운전자 영역만 추론 |
| `ILONA_DRIVER_ROI_X_MIN/X_MAX/Y_MIN/Y_MAX` | `0.0/1.0/0.0/1.0` | ROI 비율 |
| `ILONA_DRIVER_ROI_FULL_FRAME_FALLBACK` | `1` | ROI 에서 못 찾으면 전체 프레임 |
| `ILONA_DRIVER_ROI_FALLBACK_INTERVAL_FRAMES` | `1` | 폴백 주기 |
| `ILONA_HAND_INFERENCE` | `0` | 손 랜드마크. 성능 때문에 끔 |
| `ILONA_HAND_INFERENCE_INTERVAL_SEC` | `0.5` | 손 추론 주기 (최소 0.1). `HAND_INFERENCE=1` 일 때만 |
| `ILONA_HAND_RESULT_STALE_SEC` | `1.0` | 손 결과 유효 시간 |
| `ILONA_MONITORING_VIDEO` | `0` | 1 이면 `/video` 에 모니터링 오버레이 |
| `ILONA_OVERLAY_ONLY_WHILE_MONITORING` | `1` | 캘리브레이션 화면에는 오버레이를 안 그린다 |
| `ILONA_MEDIAPIPE_SKIP_SOUNDDEVICE` | `1` | MediaPipe 임포트 시 sounddevice 회피 |

### 6-7. 위치·GPS

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_LOCATION_PHONE_INTERVAL_SEC` | `1` | 폰이 GPS 를 보내는 주기. **EC2 계약이 1Hz 다** |
| `ILONA_LOCATION_FORWARD_INTERVAL_SEC` | `1` | Orin → EC2 전달 주기 |
| `ILONA_LOCATION_MAX_ACCURACY_M` | `50` | 이보다 부정확하면 버린다 |
| `ILONA_LOCATION_WINDOW_SEC` | `15` | 이동 방향 판정 창 |
| `ILONA_LOCATION_REQUEST_TIMEOUT_SEC` | `0.8` | POST 타임아웃 |
| `ILONA_LOCATION_API_TOKEN` | `''` | EC2 인증 토큰 |
| `ILONA_LOCATION_SIM_ROUTE` | `''` | 하드웨어 없이 경로 시뮬레이션 (`approach` 등) |
| `ILONA_LOCATION_SIM_DURATION_SEC` | `0` | 시뮬레이션 길이 |

### 6-8. 폰 오디오 (인형 스피커를 안 쓸 때)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_PCM_REPLY_ENABLED` | `0` | 1 이면 폰으로 PCM 을 보낸다 |
| `ILONA_PCM_INITIAL_BUFFER_MS` | `150` | 폰 재생 시작 전 버퍼 |
| `ILONA_LOCAL_AUDIO_OUTPUT` | `0` | 1 이면 Orin 스피커로 재생 |
| `ILONA_LEGACY_VOICE_BRIDGE` | `0` | 구 `/ws/voice` 브리지. 폐기 대상 |

### 6-9. 로그·기타

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ILONA_RUNTIME_RUN_ID` | `''` | 실행 식별자. 로그 디렉터리를 나눈다 |
| `ILONA_INTERVENTION_EVENT_LOG` | `logs/.../intervention_events.jsonl` | 개입 이벤트 |
| `ILONA_CONVERSATION_LOG` | `logs/.../conversation_turns.jsonl` | 대화 턴 |
| `ILONA_VOICE_LATENCY_LOG` | `logs/.../voice_latency.jsonl` | 단계별 지연 |
| `ILONA_LOCATION_LOG` | `logs/.../location_events.jsonl` | 위치 |
| `ILONA_REPLAY_OUTPUT_DIR` | `logs/intervention_replay` | 음성 재생 리플레이 |
| `ILONA_WS_PING_INTERVAL_SEC` | `30` | 앱 WebSocket PING |
| `ILONA_WS_PING_TIMEOUT_SEC` | `300` | 앱 WebSocket 타임아웃 |
| `ILONA_STARTUP_TIMEOUT_SEC` | `90` | 시작 대기 |
| `ILONA_DEBUG_RISK_OVERRIDE` | `0` | 위험도 강제(디버그) |

> **알려진 불일치**: `scripts/restart_runtime_with_pico.sh` 는
> `ILONA_INTERVENTION_EVENT_LOG` 만 새 `run_id` 로 갱신하고
> `ILONA_CONVERSATION_LOG`, `ILONA_LOCATION_LOG`, `ILONA_VOICE_LATENCY_LOG` 는
> 이전 run 디렉터리(`20260805_162035`)를 계속 가리킨다. 기능에는 영향이 없지만
> 여러 run 의 로그가 한 디렉터리에 섞인다. 로그를 run 별로 분리해야 하면
> 네 변수를 모두 `${ILONA_RUNTIME_RUN_ID}` 로 만들어야 한다.

---
---

## 7. 실행

### 7-1. 부팅 자동 기동 (배포 방식)

```bash
sudo cp scripts/ilona.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ilona
```

유닛 동작: `network-online.target` 이후 시작 → NTP 동기화를 최대 25초 대기
(RTC 가 없어 시계가 인증서보다 먼저다) → `ops/start_ilona.sh --fg` 실행.

`--fg` 인 이유 — 기본 모드의 `setsid` 분리가 systemd 관리 밖으로 나가서
`Restart` 정책이 안 먹는다.

**설치 후에는 수동 스크립트를 직접 실행하지 않는다.** 스크립트의 포트 기준 종료가
systemd 관리 프로세스를 죽이면 `Restart=on-failure` 가 다시 띄워 루프가 된다.

```bash
sudo systemctl restart ilona     # 재시작
sudo systemctl stop ilona        # 내리기 (이후 수동 실행 가능)
ops/start_ilona.sh --status      # 상태 조회는 언제든 안전
```

실측: 실제 재부팅에서 자동 기동 확인. 부팅 인스턴스의 환경변수가 그대로 실리는
것까지 프로세스 environ 으로 검증했다.

### 7-2. 수동 실행

```bash
cp ops/start_ilona.sh ~/            # 홈에 두고 쓴다
~/start_ilona.sh                    # 설정 내장, 순서대로 기동
~/start_ilona.sh --status
```

### 7-3. 기동 순서가 중요한 이유

1. 시계 동기 → 2. 인증서 확인/재발급 → 3. 런타임 → 4. 음성 캡처 프로세스

인증서를 시계보다 먼저 만들면 `not yet valid` 가 되고, 음성 캡처를 런타임보다
먼저 띄우면 붙을 대상이 없다.

---

## 8. 검증

### 8-1. 자동화 테스트

```bash
cd Edge/drowsy && source .venv/bin/activate
ILONA_EDGE_VOICE_ROOT=../edge2server \
ILONA_FRONTEND_DIST=../frontend \
  python -m unittest discover -s tests -p "test_*.py"
# -> Ran 424 tests ... OK (skipped=18)
```

**skip 18건은 Pico 펌웨어 계약 테스트다.** 펌웨어를 MCU 파트로 분리했기 때문이며,
펌웨어 경로를 주면 실제로 돈다:

```bash
ILONA_PICO_FIRMWARE=<Pico제출물>/main.py python -m unittest ...
# -> OK (skip 0)
```

테스트는 **하드웨어·외부 서버에 닿지 않는다**(전부 주입된 가짜 객체). 실물 검증은
아래와 별도다.

### 8-2. 실물 검증 체크리스트

```bash
curl -s http://127.0.0.1:8000/api/orin/status | jq
```

| 확인 | 기대 |
|---|---|
| 카메라 | `face_found: true` (얼굴을 비춘 상태) |
| 인형 | `pico.writer_alive: true`, `/dev/pico_audio` 존재 |
| 음성 서버 | `wake_voice.server_connected: true` |
| 폰 | `orin_ws_clients >= 1` |

인형 단독 재생 시험:

```bash
curl -X POST http://127.0.0.1:8000/api/orin/pico/test
# acks 에 PLAY_DONE <n>/<n> 이 오고 보낸 바이트 = 받은 바이트여야 정상
```

---

## 9. 배포 시 특이사항

실제로 겪은 것만 적는다.

| 증상 | 원인 | 조치 |
|---|---|---|
| 폰이 HTTPS 로 못 붙음 | RTC 없어 시계가 과거 → 인증서 `not yet valid` | 5-1 |
| 휴게소 추천이 전부 `stale` | 같은 원인 (GPS 타임스탬프 과거) | 5-1 |
| `/dev/pico_audio` 링크 없음 | `udevadm trigger` 기본이 `change` | 5-2, `--action=add` |
| SSH 에서 인형 접근 권한 없음 | `uaccess` 는 로컬 seat 만 | 5-2, `GROUP="audio"` |
| 카메라를 못 엶 | USB 재연결로 `videoN` 번호 밀림 | 5-3, by-id 고정 |
| 재부팅 후 프론트 사라짐 | dist 기본 경로가 `/tmp` | 5-5, 영구 경로 |
| 폰이 Orin 을 못 찾음 | dist 패치 누락 | 5-5 |
| 서비스가 죽고 살기를 반복 | 수동 스크립트와 systemd 충돌 | 7-1 |
| 인형 무음 | 앰프 `SD`(GP28) 플로팅 | MCU 파트 결선 확인 |
| 대화가 "서버 처리 중"에서 멈춤 | 음성 서버 세션 이상 | `sudo systemctl restart ilona` |

**음성 서버는 동시 세션을 하나만 받는다.** 런타임이 붙어 있는 동안
`smoke_test_remote_voice_stream.py` 를 돌리면 런타임 세션을 밀어낸다.

**`orin.local` 주의** — 폰에서 `.local` 해석이 실패한 이력이 있다. 앱 `BASE_URL`
은 IP 로 두는 편이 안전하다.

---

## 10. 설정·프로퍼티 파일 목록

| 파일 | 내용 |
|---|---|
| `drowsy/config/orin_mvp.yaml` | 개입 정책. **정책 변경은 대부분 이 파일만 고치면 된다** |
| `drowsy/config/config.yaml` | 감지 파라미터 (EAR 임계, 관찰 창 등) |
| `ops/start_ilona.sh` | 기동 스크립트. **환경변수 기본값이 여기 내장돼 있다** |
| `drowsy/scripts/ilona.service` | systemd 유닛 |
| `drowsy/scripts/99-pico-audio.rules` | udev 규칙 |
| `drowsy/requirements*.txt` | 의존성 |
| `frontend/ILONA_PATCH_MANIFEST.json` | 프론트 패치 기록 |

계정·비밀정보는 `03_db_and_accounts.md` 를 본다.

---

## 11. 더 깊은 기록

`Edge/drowsy/docs/` 에 설계·트러블슈팅 40편이 있다. 자주 찾는 것만:

| 문서 | 내용 |
|---|---|
| `34` | 포팅 매뉴얼 원본 (이 문서의 기반) |
| `22` `23` `24` | 개입 사다리 정의, 서버 연동 계약 |
| `27` `36` | 지연 최적화 과정과 수치 |
| `28` | 인형 스피커 이관 (I2S·프레이밍·결함 7건) |
| `33` | 대화 품질·연결 안정성 (프레임 동기 등) |
| `39` | 최종 상태 인수인계 |
