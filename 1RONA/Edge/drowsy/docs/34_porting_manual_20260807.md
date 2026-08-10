# 34. 포팅 매뉴얼 — 새 하드웨어에서 ILONA 를 처음부터 세우는 절차

작성: 2026-08-07
대상: 이 저장소를 처음 받은 사람이 다른 Jetson(또는 리눅스 PC)에서 같은 상태를 만들어야 할 때

---

## 0. 이 문서가 답하는 것, 답하지 않는 것

**답한다**

- 하드웨어 준비물과 결선, 없을 때 무엇이 죽는지
- OS 전제(JetPack, 그룹, udev, 시계)
- 인증서를 **처음부터 만드는 방법** (저장소에 인증서를 넣지 않은 이유 포함)
- 환경변수 **108개 전수** — 기본값, 의미, 새 머신에서 반드시 바꿔야 하는 것
- 실행 순서와 의존 관계
- **테스트가 검증하는 것 / 실물 하드웨어로만 검증되는 것의 경계**

**답하지 않는다**

- 음성 서버(노트북) 내부 구성 — 별도 저장소다. 여기서는 접속 주소만 쓴다
- EC2 백엔드 API 구현 — `docs/23`, `docs/24` 에 계약만 있다
- 안드로이드 앱 소스 — `docs/29`, `docs/32` 에 앱 팀 요구사항으로 정리했다
- `src/drowsy/rule_based.py` 판정 로직 — 팀 제공 모델 코드다

---

## 1. 하드웨어

| 부품 | 실측 사용 모델 | 없으면 |
|---|---|---|
| 보드 | Jetson Orin Nano (JetPack 6, L4T r36) | 필수. x86 리눅스에서도 런타임은 돌지만 MediaPipe 성능 미검증 |
| 카메라 | Logitech Brio 100 (USB UVC) | 감지 전체 정지. `/api/orin/status` 의 `face_found` 가 항상 false |
| 마이크 | 위 웹캠 내장 마이크 | 대화·자유발화 정지. 개입 경고(캐시 WAV)는 계속 난다 |
| 인형 스피커 | Raspberry Pi Pico + MAX98357A + 4Ω 스피커 | **선택.** 없으면 폰 오디오 경로로 되돌아간다(`ILONA_PICO_STREAM=0`) |
| 폰 | 안드로이드 (WebView 앱) | 화면·GPS·지도·통화 없음. Orin 단독으로 감지·경고는 된다 |
| 이더넷 케이블 | — | 선택. 테더링 실험 중 SSH 유지용 |

**RTC 배터리는 이 보드에 없다.** 4절을 반드시 거쳐야 한다.

### 1-0. 전원

기본은 번들 어댑터(19V). **휴대 전원도 검증했다** — USB-PD 20V/5A 보조배터리
(실측 2026-08-09): 입력 전압 변동 30초간 **32mV(0.6%)**, 부하 시 강하 0mV,
저전압·브라운아웃·스로틀 커널 경고 **0건**, 온도 44~46°C.

- 배럴잭 **5.5×2.5mm, 중심 +**. 5.5×2.1 은 헐거워 간헐 단선이 난다
- 소비는 모듈 4W + 캐리어·USB 주변기기 합쳐 **12~18W**. 100W 공급은 5~8배 여유
- 입력 범위는 9~20V 라 **20V 는 천장이다.** PD 트리거면 15V 로 내리는 편이
  마진이 크다(15V×3A=45W 로도 3배 여유)
- **가장 큰 실질 위험은 전력이 아니라 커넥터 이탈이다.** 전원이 끊기면 하드
  리부팅이고 복구에 2~3분 걸린다. 시연 전 테이프로 고정할 것

### 1-1. Pico 결선

```
Pico          MAX98357A        비고
GP0    ───►   BCLK
GP1    ───►   LRC
GP2    ───►   DIN
GP28   ───►   SD               셧다운 겸 채널 선택. 이 선이 빠지면 소리가 없다
3V3    ───►   VIN
GND    ───►   GND
                 ├─► 스피커 +
                 └─► 스피커 −
```

`SD` 가 단순 enable 이 아니라 **셧다운 겸 채널 선택**이다. 플로팅이면 앰프가 꺼진
채로 있으므로 GP28 을 HIGH 로 올려야 소리가 난다. 펌웨어가 재생 시작 시 올리고
종료 시 내린다(팝 노이즈 방지).

`GP16` → GND 는 **탈출구**다. 펌웨어가 `kbd_intr(-1)` 로 인터럽트를 막아서 REPL 이
안 잡히는데, 부팅 시 GP16 이 LOW 면 펌웨어를 실행하지 않고 REPL 로 떨어진다.
코드를 고칠 때 이 핀을 쓴다.

### 1-2. 펌웨어 굽기

1. Pico 에 MicroPython 설치 (BOOTSEL 누르고 USB 연결 → `.uf2` 복사)
2. Thonny 로 `firmware/pico/main.py` 를 Pico 의 `main.py` 로 저장
3. 재부팅 → LED 가 켜지면 대기 상태

---

## 2. OS 전제

### 2-1. 패키지

```bash
sudo apt update
sudo apt install -y python3-venv python3-dev build-essential \
                    v4l-utils libgl1 libglib2.0-0 \
                    avahi-daemon openssl curl jq
```

`v4l-utils` 는 `ILONA_CAMERA_SOURCE` 를 정할 때 카메라 by-id 경로를 확인하는 데 쓴다.
`avahi-daemon` 은 `orin.local` 이름 해석용이다(3-3 절 주의사항 참고).

**mDNS 광고 등록 (선택)** — `orin.local` 이름 해석용. **앱 동작에는 필요 없다**
(앱은 캐시 IP → 서브넷 스캔으로 찾는다). 사람이 접근할 때의 편의용이다.

```bash
sudo cp scripts/avahi-ilona.service /etc/avahi/services/ilona.service
sudo systemctl reload avahi-daemon
avahi-browse -at 2>/dev/null | grep -i ilona    # 확인
```

이름 해석이 실패하는 폰이 있어(`docs/32`) 앱은 IP 기반 탐색을 쓴다.

### 2-2. 사용자 그룹

```bash
id -nG    # video, audio 가 있어야 한다
sudo usermod -aG video,audio,plugdev,i2c $USER
# 그룹 추가는 완전 재로그인 후 적용된다
```

실측 그룹: `orin adm cdrom sudo audio dip video plugdev render i2c lpadmin gdm gpio weston-launch sambashare`

- `video` — `/dev/video*` 카메라
- `audio` — `/dev/pico_audio` (udev 규칙이 GROUP=audio 로 준다. 이유는 2-3)

### 2-3. udev — Pico 고정 경로

`/dev/ttyACM0` 번호는 재연결 순서마다 바뀐다. 심볼릭 링크로 고정한다.

```bash
sudo cp scripts/99-pico-audio.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --action=add --subsystem-match=tty
ls -l /dev/pico_audio     # -> ttyACM0 로 가는 링크
```

규칙 내용:

```
SUBSYSTEM=="tty", ATTRS{idVendor}=="2e8a", ATTRS{idProduct}=="0005",
  SYMLINK+="pico_audio", GROUP="audio", MODE="0660", TAG+="uaccess"
```

**함정 두 개** (둘 다 실측으로 걸렸다)

1. `udevadm trigger` 의 기본은 `change` 이벤트인데 `SYMLINK` 은 `add` 에서만
   만들어진다. `--action=add` 를 빼면 규칙이 맞아도 링크가 안 생긴다.
2. `GROUP` 을 `dialout` 이 아니라 `audio` 로 둔 이유 — `orin` 은 dialout 에 없고,
   넣어도 재로그인해야 한다. `TAG+="uaccess"` 만으로는 부족했다: 로컬 seat 세션에만
   ACL 이 붙어서 SSH 세션에는 적용되지 않았다(실측 `user:gdm:rw-` 만 생김).

다른 펌웨어를 쓰면 PID 가 달라질 수 있다. `lsusb | grep 2e8a` 로 확인한다.

### 2-4. 카메라 by-id 고정 — **새 머신에서 반드시 바꿔야 한다**

`/dev/videoN` 번호는 USB 재연결마다 밀린다(실측: 폰 USB 테더링 착탈 후
`video0` → `video1`). 카메라 시리얼에 묶인 by-id 경로를 쓴다.

```bash
ls -l /dev/v4l/by-id/
# usb-046d_Brio_100_2515ZBG0WB88-video-index0  <- 이 문자열은 기기마다 다르다
```

**`2515ZBG0WB88` 은 이 카메라의 시리얼이다.** 새 머신에서는 위 명령으로 얻은
값으로 `ILONA_CAMERA_SOURCE` 를 바꿔야 한다. 안 바꾸면 카메라를 못 열고
`face_found` 가 계속 false 다.

---

## 3. 설치

### 3-1. venv 두 개

런타임과 음성 캡처는 **별도 venv** 를 쓴다. MediaPipe 와 openWakeWord 의
numpy 요구가 충돌한 이력이 있다.

```bash
cd ilona-drowsy
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-orin-camera.txt      # 카메라 파이프라인
deactivate

cd ../edge2server
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
deactivate
```

버전을 정확히 재현해야 하면 `requirements-orin-camera.lock.txt` 를 쓴다.

### 3-2. 모델 파일

`models/` 에 이미 들어 있다. 별도 다운로드가 없다.

```
models/mediapipe/face_landmarker.task
models/mediapipe/hand_landmarker.task
models/drowsy_gru.onnx          165KB, 팀 제공
models/eval_report.json
```

`assets/warnings/level{1,2,3}.wav` — 서버 응답 실패 시 쓰는 캐시 경고 음성.
이것도 저장소에 있다.

### 3-3. 프론트엔드

```bash
# 빌드 산출물을 Orin 이 읽는 위치에 둔다
cp -r irona-frontend-dist /home/<user>/irona-frontend-dist
export ILONA_FRONTEND_DIST=/home/<user>/irona-frontend-dist
```

**기본값이 `/tmp/irona-dist` 다.** `/tmp` 는 재부팅 시 날아가므로 반드시
영구 경로로 덮어써야 한다.

런타임이 `frontend_pcm/frontend-bridge.js` 를 이 dist 에 주입한다. dist 자체를
수정하지 않으므로 프론트를 다시 빌드해도 UI 흐름 로직은 유지된다.

> `orin.local` 주의: 폰에서 `.local` 해석이 실패한 이력이 있다(`docs/32`).
> 앱 `BASE_URL` 은 IP 로 두는 편이 안전하다.

---

## 4. 시계 — 인증서보다 먼저

이 보드는 RTC 배터리가 없어 부팅하면 시계가 과거로 간다. 그러면

- HTTPS 서버 인증서가 `not yet valid` 로 거부돼 폰이 못 붙는다
- GPS 타임스탬프가 과거라 EC2 가 버린다
- 휴게소 추천이 전부 `stale` 로 온다

한 번만 실행하면 부팅마다 자동으로 맞는다.

```bash
sudo bash scripts/fix_ntp_once.sh
```

스크립트가 하는 일: 응답하는 NTP 서버 후보를 실제로 찔러 보고, 살아 있는 것만
`/etc/systemd/timesyncd.conf.d/zz-ilona-ntp.conf` 에 기록한다.

**`zz-` 접두어가 중요하다.** systemd 드롭인은 사전순으로 읽히고 나중 것이 이긴다.
NVIDIA 가 넣어둔 `nv-fallback-ntp.conf` 보다 뒤에 와야 우리 설정이 적용된다.

확인:

```bash
timedatectl show -p NTPSynchronized --value    # yes
```

재부팅 후에도 `yes` 여야 한다. 실측으로 RTC 없는 상태에서 재부팅을 넘겼다.

---

## 5. 인증서

### 5-1. 왜 저장소에 없는가

`certs/` 는 **의도적으로 제외했다.** CA 비밀키(`ilona-local-ca.key`)가 들어 있다.
이걸 배포하면 그 CA 를 설치한 모든 폰에 대해 누구나 임의 도메인 인증서를 만들 수
있다. 스크립트가 새로 만들면 되므로 넣을 이유가 없다.

### 5-2. 발급

```bash
bash scripts/setup_https_cert.sh <Orin의 IP>
```

만들어지는 것:

| 파일 | 권한 | 용도 |
|---|---|---|
| `certs/https/ilona-local-ca.key` | 600 | CA 비밀키. **절대 배포 금지** |
| `certs/https/ilona-local-ca.crt` | 644 | 폰에 설치할 CA. 유효기간 3650일 |
| `certs/https/orin-https.key` | 600 | 서버 비밀키 |
| `certs/https/orin-https.crt` | 644 | 서버 인증서. 유효기간 365일 |

SAN 기본값: `DNS:localhost,DNS:orin.local` + 인자로 준 IP + 현재 인터페이스의 IP
+ (`ILONA_HTTPS_INCLUDE_HOTSPOT_RANGES=1` 이면) 흔한 테더링 게이트웨이 대역.

주소를 추가하려면:

```bash
ILONA_HTTPS_EXTRA_HOSTS='192.168.49.1,10.150.198.5' bash scripts/setup_https_cert.sh
```

### 5-3. 폰에 CA 설치

앱은 이 CA 를 **앱 리소스로 번들**해서 신뢰한다
(`app/src/main/res/raw/ilona_local_ca.crt` + `network_security_config.xml` 의
`<certificates src="@raw/ilona_local_ca" />`). 사용자가 폰 설정에서 CA 를
설치하는 절차는 **없다.**

**대신 CA 를 새로 만들면 APK 를 다시 빌드해야 한다** — 앱 안의 CA 와 Orin 의 CA 가
같아야 한다. 제출물에 `certs/` 가 없으므로 새 머신에서는 이 점을 반드시 확인한다.
서버 인증서만 바뀌는 경우(주소 변경)는 앱과 무관하다.

### 5-4. 주소가 바뀌면

재발급을 하는 것은 런타임이 아니라 **기동 스크립트**다. `start_ilona.sh` 가
5/6 단계에서 `setup_https_cert.sh` 를 매번 돌려 현재 주소를 SAN 에 넣는다.
그래서 **핫스팟에 붙은 뒤에 기동해야** 그 주소가 인증서에 들어간다.

CA 는 재사용하므로 **폰에 CA 를 다시 설치할 필요가 없다.** 스크립트가 어느 쪽인지
출력으로 알려준다:

```
reused CA certificate: ...   (no phone reinstall needed)
created CA certificate: ...  ** reinstall this on the phone **
```

두 번째 줄이 나오면 폰 재설치가 필요하다. `certs/` 를 지웠을 때만 나온다.

현재 주소가 이미 인증서에 있는지 미리 보려면:

```bash
bash scripts/probe_tethering.sh
```

### 5-5. 주소 변경 자동 추적 — NetworkManager 훅 (권장)

5-4 는 **기동 시점**에만 돈다. 이미 떠 있는 상태에서 다른 핫스팟으로 옮기면
주소가 바뀌어도 인증서가 따라가지 않는다. 그러면 폰이 HTTPS 를 거부하고,
secure context 가 사라져 **GPS 까지 죽는다**.

이 훅을 깔면 주소를 새로 받는 순간 인증서가 따라간다.

```bash
sudo cp scripts/50-ilona-cert-dispatcher /etc/NetworkManager/dispatcher.d/50-ilona-cert
sudo chown root:root /etc/NetworkManager/dispatcher.d/50-ilona-cert
sudo chmod 755      /etc/NetworkManager/dispatcher.d/50-ilona-cert
```

확인:

```bash
ls -l /etc/NetworkManager/dispatcher.d/ | grep ilona
```

**소유자가 root 이고 755 여야 NetworkManager 가 실행한다** — 권한이 다르면
조용히 무시된다.

이 훅이 없으면 "핫스팟에 붙은 뒤에 런타임을 켜라"는 순서를 사람이 기억해야
한다. 시연 현장에서 틀리기 쉬운 조건이라 설치를 권한다.

---

## 6. 환경변수 전수 (108개)

`(★)` = **새 머신에서 반드시 바꿔야 함**
`(실측)` = 계측으로 정한 값. 근거는 `scripts/restart_runtime_with_pico.sh` 주석에 있다

이 목록이 최신인지 확인하려면:

```bash
grep -rhoE '\b(ILONA|ORIN_CALLBACK)_[A-Z0-9_]+\b' --include=*.py --include=*.sh \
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
| `ILONA_PROJECT_ROOT` | `$HOME/ilona-drowsy` | 저장소 경로. 런타임이 아니라 **기동 스크립트**(`start_ilona.sh`, `demo_console.sh`)가 읽는다. 홈 아래 기본 위치를 쓰면 지정할 필요 없다 |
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

## 7. 실행

### 7-1. 순서가 중요한 이유

```
1. 네트워크를 먼저 붙인다 (Wi-Fi / 핫스팟 / 테더링)
      ↓  주소가 정해져야 인증서를 그 주소로 발급할 수 있다
2. 시계 확인   timedatectl show -p NTPSynchronized --value  -> yes
      ↓  시계가 과거면 인증서가 not yet valid 로 거부된다
3. 인증서      bash scripts/setup_https_cert.sh <IP>
      ↓
4. 런타임      bash start_drowsy_phone_test.sh
      ↓  런타임이 edge2server 캡처 프로세스를 자식으로 띄운다
5. 폰 접속     https://<IP>:8443
```

**핫스팟에 붙기 전에 런타임을 띄우면** 인증서가 엉뚱한 주소로 발급된다. 런타임이
시작 시 자동 재발급하긴 하지만, 순서를 지키는 게 확실하다.

### 7-2. 부팅 자동 기동 — **이걸 해야 "전원만 꽂으면" 이 성립한다**

시연장에는 SSH 콘솔이 없을 수 있다. 유닛을 설치하면 전원만으로 뜬다.

```bash
sudo cp scripts/ilona.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ilona
```

유닛이 하는 일: `network-online.target` 이후 시작 → NTP 동기화를 최대 25초
대기(RTC 없는 보드라 인증서보다 시계가 먼저다) → `~/start_ilona.sh --fg` 실행.
`--fg` 인 이유는 기본 모드의 `setsid` 분리가 systemd 밖으로 나가 `Restart`
정책이 안 먹기 때문이다.

**설치 후에는 수동 스크립트를 직접 실행하지 말 것.** 스크립트의 포트 기준
종료가 systemd 관리 프로세스를 죽이면 `Restart=on-failure` 가 다시 띄워서
서로 죽고 살리는 루프가 된다.

```bash
sudo systemctl restart ilona    # 재시작
sudo systemctl stop ilona       # 내리기 (이후 수동 스크립트 사용 가능)
~/start_ilona.sh --status       # 상태 조회는 언제든 안전
```

실측 2026-08-09: 실제 재부팅에서 자동 기동 확인. 부팅 인스턴스에 환경변수가
그대로 실리는 것까지 프로세스 environ 으로 검증했다.

### 7-3. 두 가지 시작 방법

```bash
# (a) 기본 — 폰 오디오 경로
bash start_drowsy_phone_test.sh

# (b) 지금 시연 구성 그대로 — 인형 스피커 + 실측 고정값
bash scripts/restart_runtime_with_pico.sh
```

(b) 에 실측으로 정한 값이 근거 주석과 함께 전부 들어 있다. **새 머신에서는
6-1 절의 `(★)` 항목을 그 머신 값으로 고쳐야 한다.**

(b) 는 기존 프로세스를 **포트 기준**으로 죽인다. 패턴 매칭을 쓰지 않는 이유:
느슨한 패턴은 그 문자열을 포함한 다른 셸 명령까지 매치해서 호출자를 죽였고
(실측 exit 144), 앵커로 묶으면 절대경로/상대경로 차이로 아무것도 못 죽여
포트가 안 비었다(실측 `address already in use`, exit 3).

---

## 8. 검증 — 무엇이 가짜이고 무엇이 실물인가

**이 절이 재현 신뢰도의 핵심이다.**

### 8-1. 테스트 424개는 하드웨어에 닿지 않는다

```bash
cd ilona-drowsy && source .venv/bin/activate
python -m unittest discover -s tests -p "test_*.py"
# -> Ran 424 tests ... OK
```

카메라·Pico·마이크·음성 서버·EC2 가 **하나도 없어도 전부 통과한다.** 있어도
쓰지 않는다. 전부 주입된 가짜 객체로 돈다:

| 가짜 | 대체 대상 | 검증하는 것 |
|---|---|---|
| `FakeSerial` | Pico USB CDC | `AUD0` 프레이밍, 명령 바이트, 청크 분할, 스트림 잠금 |
| `FakeClient` | 앱 WebSocket | 이벤트 순서, ACK 처리, 스냅샷 필드 |
| `FakeVoice` | 음성 서버 | 세션 상태, 재연결, PING, 커밋 시퀀스 |
| `FakePhoneAudio` | 폰 오디오 허브 | 팬아웃, 뮤트 게이트, 중복 재생 방지 |
| 파일 내용 단정 | 프론트 브리지 JS | 경로 가드, 전체화면 조건, 네비 표시 규칙 |

즉 **테스트는 로직 계약을 검증하고, 배선이 실제로 소리를 내는지는 검증하지 않는다.**
이 경계를 분명히 해둔다.

### 8-2. 실물이 붙었을 때 실제로 잡는가 — 그렇다, 단 런타임에서만

런타임은 **탐색해서 있으면 쓰고, 없으면 우회한다.** 테스트가 아니라 런타임 경로다.

| 하드웨어 | 탐색 방식 | 없을 때 |
|---|---|---|
| Pico | `/dev/pico_audio` → `/dev/ttyACM*` 순서로 열어 본다 | `available()=false`, 폰 오디오로 폴백 |
| 카메라 | `ILONA_CAMERA_SOURCE` 를 `cv2.VideoCapture` 로 연다 | `face_found` 항상 false, 개입 안 걸림 |
| 마이크 | `ILONA_AUDIO_INPUT_MATCH` 이름으로 찾는다 | 캡처 프로세스가 안 뜬다. 경고는 계속 난다 |
| 음성 서버 | WS 접속 시도 + 재연결 | 캐시 WAV 로 폴백(6-3 의 4초) |
| 폰 | `/ws/orin` 접속을 기다린다 | `connected_clients=0`, 화면·GPS 없음 |

**그래서 실물 검증은 런타임을 띄우고 엔드포인트로 따로 해야 한다.** 8-3 이 그 절차다.

### 8-3. 실물 검증 체크리스트 (실측값 포함)

런타임을 띄운 뒤 순서대로 확인한다. 오른쪽이 **이 보드에서 실제로 나온 값**이다.

```bash
# 1) 인형 스피커 — 직렬 경로
curl -s http://127.0.0.1:8000/api/orin/pico | python3 -m json.tool
#    "available": true, "device": "/dev/pico_audio"

# 2) 인형 스피커 — 재생 (소리가 실제로 나야 한다)
curl -X POST "http://127.0.0.1:8000/api/orin/pico/test?level=1"
#    acks: ["STARTED", "PLAY_DONE 104320/104320"]
#    first_audio_ms 3.4~9        <- 호스트가 첫 청크를 밀어넣기까지
#    play_done_ms  ~3335         <- 3.3초 음원을 끝까지 재생

# 3) 허브 → 인형 전 구간 (스트리밍 배선)
curl -X POST "http://127.0.0.1:8000/api/orin/pico/test-stream?level=1"

# 4) 카메라
curl -s http://127.0.0.1:8000/api/orin/status | python3 -c \
  'import sys,json; d=json.load(sys.stdin); print(d["detection"]["face_found"])'
#    True  (얼굴이 카메라에 있을 때)

# 5) 음성 서버 연결
curl -s http://127.0.0.1:8000/api/orin/status | python3 -c \
  'import sys,json; print(json.load(sys.stdin)["voice"])'
#    session 상태와 재연결 횟수

# 6) 경고 강제 발사 — 인형에서 소리가 나야 한다
curl -X POST http://127.0.0.1:8000/api/orin/debug/level1-warning

# 7) 비상 통화 인텐트 (폰 필요)
curl -X POST "http://127.0.0.1:8000/api/orin/debug/emergency-call?number=01012345678"

# 8) 폰 접속
#    https://<IP>:8443 -> 캘리브레이션 -> "안전운전 부탁해요" -> 버튼 -> 실시간 영상
```

**`PLAY_DONE 104320/104320`** 처럼 보낸 바이트와 받은 바이트가 같아야 한다. 다르면
중간에 잘렸다는 뜻이다. (초기에 `read(64)` 블로킹 때문에 0.94초가 잘리고
`first_audio_ms` 가 ~1002ms 로 잘못 보고된 버그가 있었다 — `docs/28`)

### 8-4. 하드웨어 없이 어디까지 볼 수 있나

| 볼 수 있음 | 볼 수 없음 |
|---|---|
| 424개 테스트 전부 | 실제 소리 |
| 개입 사다리 상태 전이 | 실제 졸음 판정 정확도 |
| 이벤트/ACK 프로토콜 | 카메라 프레임레이트 |
| 프론트 UI 흐름 규칙 | 폰 화면 렌더링 |
| 위치 시뮬레이션(`ILONA_LOCATION_SIM_ROUTE=approach`) | GPS 정확도 |

---

## 9. 새 머신 포팅 체크리스트

순서대로 하면 된다. `(★)` 는 6-1 절 표와 같다.

- [ ] 1. `sudo apt install` (2-1)
- [ ] 2. 그룹 추가 후 **완전 재로그인** (2-2)
- [ ] 3. udev 규칙 설치, `/dev/pico_audio` 확인 (2-3)
- [ ] 4. `ls -l /dev/v4l/by-id/` → **`ILONA_CAMERA_SOURCE` 를 이 머신 값으로** (★)
- [ ] 5. venv 두 개 생성 (3-1)
- [ ] 6. dist 를 영구 경로에 두고 **`ILONA_FRONTEND_DIST` 지정** (★)
- [ ] 7. `ILONA_EDGE_VOICE_ROOT` 를 이 머신의 edge2server 경로로 (★)
- [ ] 8. `sudo bash scripts/fix_ntp_once.sh` → `NTPSynchronized=yes` (4)
- [ ] 9. 네트워크 연결 후 `bash scripts/setup_https_cert.sh <IP>` (5)
- [ ] 10. 앱에 번들된 CA 가 이 머신의 CA 와 같은지 확인 (5-3) — 다르면 APK 재빌드
- [ ] 10-1. **NetworkManager 훅 설치** (5-5) — 이동 중 주소가 바뀌어도 인증서가 따라간다
- [ ] 10-2. mDNS 광고 등록 (2-1) — `avahi-ilona.service`
- [ ] 11. `ILONA_EDGE_VOICE_WS_URL` / `ILONA_EDGE_VOICE_SERVER_URL` 을 음성 서버 주소로 (★)
- [ ] 12. `ILONA_LOCATION_POST_URL` / `ILONA_REST_RECOMMENDATIONS_URL` 을 백엔드 주소로 (★)
- [ ] 13. Pico 펌웨어 굽기 (1-2)
- [ ] 14. `python -m unittest discover -s tests` → 424 OK
- [ ] 15. **`sudo systemctl enable --now ilona`** (7-2) — 전원만으로 뜨게
- [ ] 16. 런타임 시작 후 8-3 체크리스트 전부
- [ ] 17. 폰에서 `https://<IP>:8443`

### 9-1. 저장소 배치

테스트는 저장소 밖 두 곳을 참조한다(`tests/_paths.py` 가 해석한다). **형제
디렉터리로 두면 설정 없이 자동으로 찾는다.**

```
<어디든>/
  ilona-drowsy/            <- 이 저장소
  edge2server/             <- 음성 캡처
  irona-frontend-dist/     <- 프론트 빌드 산출물
```

다른 배치를 쓰면 환경변수로 알려준다. 런타임이 쓰는 것과 같은 변수다.

```bash
ILONA_EDGE_VOICE_ROOT=/opt/ilona/edge2server \
ILONA_FRONTEND_DIST=/opt/ilona/dist \
  python -m unittest discover -s tests
```

실측 (2026-08-07, `/tmp` 의 다른 경로에서):

| 조건 | 결과 |
|---|---|
| 이 보드 (모든 것이 제자리) | **424 OK** |
| 형제 디렉터리 배치, env 없음, 다른 경로 | **424 OK** |
| env 로 명시 지정, 다른 경로 | **424 OK** |
| edge2server·dist·certs 전부 없음 | **368 OK, 12 skipped, 실패 0** |

마지막 줄이 중요하다. 하드웨어도 부속 저장소도 인증서도 없는 머신에서 **실패 없이**
368개가 돈다. 나머지 9개(`test_voice_stream_protocol.py`)는 모듈 단위로 skip 된다 —
`edge2server` 를 import 해야 하는 테스트라서 없으면 검증할 대상 자체가 없다.

`tests/test_repo_portability.py` 가 이 성질을 지킨다: 테스트 파일에 절대 홈 경로가
다시 박히면 실패하고, 6절 환경변수 표에서 빠진 변수가 있으면 그 이름을 알려준다.

> 초기에는 이 경로들이 절대경로로 박혀 있었다. 그러면 다른 머신에서
> `FileNotFoundError` 는 **FAIL** 로, `ModuleNotFoundError` 는 **수집 단계 ERROR**
> 로 잡혀서, 받는 사람이 자기 잘못인지 원래 그런 건지 알 수 없다.
> 번들 파일명(`index-CbDPYPeH.js`)의 Vite 내용 해시도 박혀 있어서 프론트를 다시
> 빌드하면 깨졌다. 지금은 glob 으로 찾는다.

---

## 10. 트러블슈팅 색인

증상으로 찾는다. 각 문서는 **증상 → 실측 로그 → 원인 → 조치 → 검증** 순서다.

| 증상 | 문서 |
|---|---|
| 인형에서 소리가 안 난다 / 중간에 끊긴다 | `28` |
| 음성 지연이 크다 | `27` (10.2초 → 1.3초 서사) |
| 같은 답변이 두 번 나온다 | `33` |
| 자유 대화가 졸음 맥락처럼 대답한다 | `33` |
| 경고가 연달아 나온다 (4초 텀이 안 지켜짐) | `33` |
| 연결이 자주 끊긴다 | `33` (keepalive), `30` |
| 카메라를 못 잡는다 / 번호가 밀렸다 | `33` (by-id), 이 문서 2-4 |
| 폰이 `.local` 로 Orin 을 못 찾는다 | `32` |
| 5GHz 핫스팟이 안 잡힌다 | `30` (규제 도메인 `no IR`) |
| 테더링 주소가 계속 바뀐다 | `30` (Android `PrivateAddressCoordinator`) |
| 시계가 과거로 간다 / 인증서 거부 | 이 문서 4절 |
| 휴게소 안내가 안 뜬다 | `25`, `26`, `29` |
| UI 흐름이 이상하다 (캘리브레이션·전체화면) | `33` |
| 서버 연동 계약 확인 | `22`~`24` |

진단 스크립트:

| 스크립트 | 용도 |
|---|---|
| `scripts/fix_ntp_once.sh` | 응답하는 NTP 서버 탐지 후 영구 설정 |
| `scripts/probe_tethering.sh` | 테더링 대역·UDP 123·인증서 SAN 적중 측정 |
| `scripts/tethering_session.sh` | SSH 가 끊겨도 계속되는 백그라운드 측정 |
| `scripts/check_js_syntax.js` | 프론트 브리지 구문 검사 (`gjs` 사용, node 불필요) |
| `scripts/setup_https_cert.sh` | 인증서 발급·자가 치유 |
| `scripts/restart_runtime_with_pico.sh` | 시연 구성 그대로 재시작 |

---

## 11. 비밀정보 취급

저장소에 **넣지 않은 것**:

- `certs/` — CA 비밀키. `scripts/setup_https_cert.sh` 로 새로 만든다
- Wi-Fi 암호 — `scripts/connect_hotspot.sh` 의 자리는 `<암호>` 로 비워 뒀다
- 전화번호 — `ILONA_EMERGENCY_CALL_NUMBER` 기본값은 빈 문자열
- 발화 녹음(`edge2server/turns/`) — 개인정보
- `logs/` — 실행 기록. 근거로 인용한 수치는 문서 본문에 옮겨 적었다

`ORIN_CALLBACK_TOKEN` 은 실행마다 `secrets.token_urlsafe` 로 새로 만든다.
저장된 값이 없다.

비상 통화 로그에는 **번호 뒷자리만** 남긴다(`number_suffix`). 전체 번호를
이벤트 로그에 쓰지 않는다.
