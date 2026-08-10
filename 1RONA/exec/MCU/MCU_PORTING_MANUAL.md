# ILONA MCU 포팅 매뉴얼

## 1. 목적

이 문서는 ILONA 프로젝트의 인형 음성 출력 MCU를 다른 Raspberry Pi Pico에
재현하기 위한 포팅 절차를 정리합니다.

Pico는 Jetson Orin Nano에서 생성된 PCM 오디오를 USB CDC로 수신하고,
MAX98357A에 I2S로 전달하여 인형 내부 스피커로 재생합니다.

```text
Jetson Orin Nano
      │
      │ USB CDC
      │ AUD0 binary frame
      ▼
Raspberry Pi Pico (RP2040)
      │
      │ I2S
      ▼
MAX98357A
      │
      │ BTL speaker output
      ▼
3W / 8Ω Speaker
```

동시에 Pico는 Orin이 지정한 음성 종류에 따라 LED 2개를 제어합니다.

- 대기: OFF
- 일반 대화 재생 중: 고정 ON
- 졸음 경고 재생 중: 빠른 점멸
- 재생 종료/STOP: OFF

일반 대화/졸음 경고 판단은 Pico가 하지 않습니다.
Orin이 `PLAY_START`의 `led_mode`로 상태를 전달합니다.

---

## 2. 제출 파일

프로젝트 루트 기준:

```text
MCU/
├── main.py
└── README.md

exec/
└── MCU/
    └── MCU_PORTING_MANUAL.md
```

- `MCU/main.py`: Pico에 배포하는 최종 펌웨어
- `MCU/README.md`: MCU 소스 요약
- `exec/MCU/MCU_PORTING_MANUAL.md`: 재현/포팅 문서

별도 MCU 빌드 산출물은 없습니다.
MicroPython 런타임은 공식 Raspberry Pi Pico용 UF2를 사용합니다.

---

## 3. 재현 기준 환경

| 구분 | 기준 |
|---|---|
| MCU | Raspberry Pi Pico |
| SoC | RP2040 |
| MicroPython | v1.28.0 / RPI_PICO |
| IDE / 배포 도구 | Thonny 5.0.0 |
| Audio AMP | MAX98357A I2S Class-D module |
| Speaker | 3W / 8Ω |
| Host | NVIDIA Jetson Orin Nano |
| Host 통신 | USB CDC |
| Audio bus | I2S |
| 서비스 PCM | 16 kHz / signed 16-bit little-endian / mono |
| Pico 배포 파일 | `/main.py` |
| Orin 연동 모듈 | `src/orin/pico_audio.py` |

MicroPython의 `machine.I2S` API는 해당 버전에서도 Technical Preview이므로,
재현 시 런타임 버전을 위와 같이 고정합니다.

---

## 4. BOM

재현에 필요한 MCU 측 부품입니다.

| 부품 | 수량 | 비고 |
|---|---:|---|
| Raspberry Pi Pico (RP2040) | 1 | Pico W/Pico 2가 아닌 본 구성 기준 보드 |
| MAX98357A I2S 앰프 모듈 | 1 | GAIN 미연결 |
| 3W / 8Ω 스피커 | 1 | 실제 사용 세트 |
| LED | 2 | 인형 표시용 |
| 220Ω 저항 | 2 | LED별 직렬 전류 제한 |
| USB 데이터 케이블 | 1 | 충전 전용 케이블 사용 금지 |
| 점퍼/배선 | 필요 수량 | 공통 GND 구성 |
| GP16-GND 점퍼 | 선택 | 정비/DEV MODE용 |

---

## 5. 전체 배선

### 5.1 MAX98357A ↔ Pico

| 기능 | MAX98357A | Pico GPIO / 전원 | Pico physical pin |
|---|---|---|---:|
| Bit Clock | BCLK | GP0 | 1 |
| Word Select | LRC / LRCLK | GP1 | 2 |
| Audio Data | DIN | GP2 | 4 |
| Enable / Channel select | SD / SD_MODE | GP28 | 34 |
| Power | VIN | VBUS (USB 5V) | 40 |
| Ground | GND | GND | GND pin 중 하나 |
| Gain | GAIN | 미연결 | - |

본 구성은 Orin과 Pico가 USB로 연결되어 있으므로 Pico의 VBUS에서 USB 5V를
MAX98357A VIN에 공급합니다.

MAX98357A는 2.5V~5.5V 단일 전원 범위의 장치이며, 본 구성은 5V를 사용합니다.

### 5.2 스피커

```text
MAX98357A SPK+ (OUTP) ───── Speaker ───── MAX98357A SPK- (OUTN)
```

스피커는 **3W / 8Ω** 제품을 사용합니다.

MAX98357A 출력은 BTL(Class-D differential output)이므로
**SPK+ 또는 SPK-를 GND에 연결하지 않습니다.**

### 5.3 LED

```text
GP14 ── 220Ω ── LED 1 ── GND
GP15 ── 220Ω ── LED 2 ── GND
```

LED는 VBUS 5V에서 직접 구동하는 것이 아니라
Pico의 **3.3V GPIO GP14/GP15**에서 제어합니다.

| LED | Pico GPIO | physical pin |
|---|---|---:|
| LED 1 | GP14 | 19 |
| LED 2 | GP15 | 20 |

저항과 LED의 직렬 순서는 전기적으로 바뀌어도 되지만 LED 극성은 맞춰야 합니다.

### 5.4 DEV MODE

| 기능 | Pico |
|---|---|
| DEV MODE input | GP16 (physical pin 21) |

정상 운용에서는 GP16을 연결하지 않습니다.
내부 `PULL_UP`으로 HIGH가 되어 `main.py`가 정상 실행됩니다.

펌웨어 정비가 필요할 때:

1. Pico 전원을 분리합니다.
2. GP16을 GND에 연결합니다.
3. Pico를 다시 USB에 연결합니다.
4. 펌웨어 main loop가 실행되지 않은 상태에서 Thonny로 파일을 수정합니다.
5. 작업 후 전원을 분리하고 GP16-GND 점퍼를 제거합니다.
6. 다시 부팅합니다.

정상 펌웨어 실행에서는 `micropython.kbd_intr(-1)`을 사용하므로,
PCM 데이터의 `0x03`, `0x04`가 Ctrl-C/Ctrl-D로 오인되어 재생 펌웨어가
중단되는 것을 방지합니다.

---

## 6. MAX98357A 설정

### SD / SD_MODE

GP28을 HIGH로 직접 구동합니다.

이 설정은:

- MAX98357A 활성화
- Left channel 선택

용도입니다.

MicroPython `I2S.MONO`의 TX 동작은 같은 mono sample을 Left/Right 양쪽
I2S slot에 기록하므로, MAX98357A가 Left channel을 선택해도 동일한 mono
음성이 정상 출력됩니다.

### GAIN

GAIN 핀은 **미연결** 상태로 사용합니다.

MAX98357A 기준 미연결 gain은 **9 dB**입니다.

소프트웨어 볼륨 변경은 사용하지 않습니다.

---

## 7. MicroPython 설치

재현 기준은 **MicroPython v1.28.0 / Raspberry Pi Pico(RPI_PICO)** 입니다.

### BOOTSEL + UF2 설치

1. Pico의 USB를 분리합니다.
2. BOOTSEL 버튼을 누른 상태로 USB를 연결합니다.
3. PC에 `RPI-RP2` mass-storage 장치가 나타나는지 확인합니다.
4. MicroPython 공식 Raspberry Pi Pico 다운로드 페이지에서
   **RPI_PICO v1.28.0 UF2**를 받습니다.
5. 해당 UF2를 `RPI-RP2` 드라이브에 복사합니다.
6. 복사 완료 후 Pico가 자동 재부팅됩니다.

주의:

- `RPI_PICO` 이미지를 사용합니다.
- Pico W / Pico 2 / Pico 2 W용 이미지를 사용하지 않습니다.

---

## 8. Thonny 설정

기준 IDE는 **Thonny 5.0.0**입니다.

1. Thonny를 실행합니다.
2. Pico를 USB 데이터 케이블로 연결합니다.
3. 인터프리터를 `MicroPython (Raspberry Pi Pico)` 계열로 설정합니다.
4. Pico가 연결된 USB serial 포트를 선택합니다.
5. Shell에 MicroPython REPL이 연결되는지 확인합니다.

설치된 런타임 확인:

```python
import os
print(os.uname())
```

재현 기준에서는 `release`가 `1.28.0`인 RPI_PICO 환경을 사용합니다.

---

## 9. main.py 배포

GitLab에서 프로젝트를 clone한 뒤 다음 파일을 사용합니다.

```text
MCU/main.py
```

Thonny에서:

1. `MCU/main.py`를 엽니다.
2. `Save as`를 선택합니다.
3. 저장 대상을 Raspberry Pi Pico로 선택합니다.
4. Pico 내부 파일시스템 루트에 **`main.py`** 이름으로 저장합니다.

확인:

```python
import os
print(os.listdir())
```

최소한 다음 파일이 보여야 합니다.

```text
['main.py']
```

**Run 버튼으로 한 번 실행하는 것만으로는 배포가 완료되지 않습니다.**
Pico 내부에 `/main.py`로 저장되어야 전원을 다시 켰을 때 자동 실행됩니다.

배포 후 GP16-GND DEV 점퍼가 제거된 상태에서 Pico를 재부팅합니다.

---

## 10. 부팅 확인

정상 부팅 시 Pico는 USB CDC stdout으로 다음 줄을 보냅니다.

```text
READY
```

대기 상태에서는 LED 2개가 모두 OFF입니다.

USB CDC를 사용하므로 UART baudrate 설정은 없습니다.
OS에서 보이는 serial device 경로는 환경에 따라 달라질 수 있으며,
해당 포트 선택/탐색은 Orin 측 연동 모듈에서 처리합니다.

---

## 11. Orin ↔ Pico 프로토콜

Orin 측 대응 파일:

```text
src/orin/pico_audio.py
```

### 11.1 공통 frame

```text
Magic       4 bytes   "AUD0"
Command     1 byte
PayloadLen  4 bytes   unsigned big-endian
Payload     N bytes
```

즉 header 크기는 9 bytes입니다.

명령 번호는 REPL 제어문자와 충돌하지 않도록 `0x81`부터 사용합니다.

| 명령 | 값 | 설명 |
|---|---:|---|
| PING | 0x81 | 연결/READY 확인 |
| PLAY_START | 0x82 | 재생 시작 |
| PCM_CHUNK | 0x83 | PCM 데이터 |
| PLAY_END | 0x84 | 현재 스트림 종료 |
| STOP | 0x85 | 즉시 중지 |
| SET_VOLUME | 0x86 | 현재 미지원, 호환 응답만 반환 |

### 11.2 PLAY_START

기존 호환 형식:

```text
rate       uint32 BE
channels   uint16 BE
bits       uint16 BE
total      uint32 BE
```

Python:

```python
struct.pack(">IHHI", rate, channels, bits, total)
```

총 12 bytes.

LED mode 포함 형식:

```text
rate       uint32 BE
channels   uint16 BE
bits       uint16 BE
total      uint32 BE
led_mode   uint8
```

Python:

```python
struct.pack(">IHHIB", rate, channels, bits, total, led_mode)
```

총 13 bytes.

필드 의미:

| 필드 | 의미 |
|---|---|
| `rate` | sample rate(Hz), 서비스 기준 16000 |
| `channels` | 반드시 1 |
| `bits` | 반드시 16 |
| `total` | 이번 스트림의 전체 **PCM byte 수**. 미리 알 수 없는 스트리밍은 0 |
| `led_mode` | 0=OFF, 1=일반 대화, 2=졸음 경고 |

12-byte 기존 `PLAY_START`가 오면 Pico는 자동으로 `led_mode=1`로 처리합니다.

### 11.3 PCM_CHUNK

`PCM_CHUNK` payload는 raw audio byte입니다.

서비스 기준:

```text
signed PCM16
little-endian
mono
16 kHz
```

주의:

- **프레임 Header 및 PLAY_START 정수 필드는 big-endian**
- **PCM16 sample 자체는 little-endian**

두 endian 규칙을 혼동하지 않습니다.

Pico는 PCM 청크마다 별도 ACK를 보내지 않습니다.

### 11.4 PLAY_END / PLAY_DONE

Orin이 모든 PCM 청크 전송 후 `PLAY_END`를 보내면 Pico는 남은 오디오가 실제로
재생될 때까지 기다린 후 I2S를 deinit하고 LED를 끕니다.

그 다음:

```text
PLAY_DONE <received>/<expected>
```

형태로 응답합니다.

`total=0` 스트리밍인 경우 실제 수신 byte 수를 expected 값으로 사용합니다.

### 11.5 LED mode

| 값 | 의미 | 동작 |
|---:|---|---|
| 0 | OFF | 음성 재생 중에도 LED OFF |
| 1 | NORMAL | 실제 첫 PCM부터 LED 고정 ON |
| 2 | WARNING | 실제 첫 PCM부터 LED 빠른 점멸 |

WARNING은 120 ms마다 ON/OFF를 전환하므로,
완전한 점멸 주기는 약 240 ms입니다.

LED는 `PLAY_START` 수신 즉시 켜지는 것이 아니라
**첫 PCM이 실제 I2S에 들어가는 순간부터** 동작합니다.

```text
PLAY_START
    ↓
PCM_CHUNK (first)
    ↓
음성 시작 + LED 동작 시작
    ↓
...
    ↓
PLAY_END
    ↓
실제 재생 종료
    ↓
I2S OFF + LED OFF
    ↓
PLAY_DONE
```

---

## 12. Pico 응답 문자열

정상 응답:

```text
READY
STARTED
PLAY_DONE <received>/<expected>
STOPPED
BUFFER_OK volume_ignored
```

대표 오류:

```text
ERROR unsupported_channels:<n>
ERROR unsupported_bits:<n>
ERROR i2s_init:<message>
ERROR i2s_write:<message>
ERROR no_active_stream
ERROR stream_timeout
ERROR payload_timeout
ERROR bad_start_payload
ERROR unknown_command:<n>
ERROR fatal:<message>
```

모든 응답은 newline으로 끝나는 ASCII/UTF-8 text line입니다.

---

## 13. 오디오 설정

펌웨어에서 강제하는 값:

- channels = 1
- bits = 16
- I2S format = `I2S.MONO`
- I2S TX buffer = 40000 bytes

서비스에서 사용하는 값:

- sample rate = 16000 Hz
- signed PCM16 little-endian
- mono

MAX98357A는 본 구성에서 GAIN 핀을 미연결해 9 dB gain으로 사용합니다.

`CMD_SET_VOLUME`은 실제 볼륨을 변경하지 않고:

```text
BUFFER_OK volume_ignored
```

만 반환합니다.

---

## 14. 검증 절차

### 14.1 부팅

확인 조건:

- Pico USB serial 인식
- `/main.py` 자동 실행
- LED 2개 OFF
- Orin PING에 `READY` 반환

### 14.2 일반 대화

Orin이 `led_mode=1`로 `PLAY_START`를 전송합니다.

예상:

1. `STARTED`
2. 첫 PCM부터 스피커 음성 출력
3. 첫 PCM부터 LED 2개 고정 ON
4. 재생 완료 후 LED OFF
5. `PLAY_DONE` 반환

### 14.3 졸음 경고

Orin이 `led_mode=2`로 `PLAY_START`를 전송합니다.

예상:

1. `STARTED`
2. 스피커 경고 음성 출력
3. LED 2개가 120 ms 간격으로 빠르게 ON/OFF
4. 재생 완료 후 LED OFF
5. `PLAY_DONE` 반환

### 14.4 STOP

재생 도중 `CMD_STOP(0x85)`을 보내면:

- I2S 종료
- LED OFF
- `STOPPED` 반환

---

## 15. 시연 시 MCU 확인 포인트

전체 프로젝트 시연 시 MCU 관점의 확인 순서는 다음과 같습니다.

1. 시스템 대기 중 인형 LED가 꺼져 있음
2. 일반 대화 TTS가 재생되면 인형 스피커에서 음성이 출력되고 LED가 켜짐
3. 졸음 상태가 감지되어 경고 음성이 재생되면 LED가 빠르게 점멸
4. 음성이 끝나면 LED가 다시 꺼짐
5. 다음 일반 대화/경고에서도 이전 LED mode가 남지 않고 새 `PLAY_START` 기준으로 동작

전체 서비스 화면 클릭 순서 및 Edge/EC2/Server 연동 시연 순서는
최종 `exec` 프로젝트 공통 시연 시나리오에서 통합 정리합니다.

---

## 16. 장애 대응

### Pico는 보이는데 소리가 나지 않음

우선 확인:

1. MAX98357A VIN → Pico VBUS(USB 5V)
2. MAX98357A GND ↔ Pico GND
3. BCLK → GP0
4. LRC → GP1
5. DIN → GP2
6. SD → GP28
7. 스피커가 SPK+ / SPK- 사이에 연결됨
8. Orin 로그에 `STARTED`, `PLAY_DONE`이 보이는지 확인

`PLAY_DONE`은 정상인데 무음이면 특히 앰프 전원, SD_MODE, DIN/BCLK/LRC 및
스피커 단자 연결을 확인합니다.

### LED가 켜지지 않음

1. GP14/GP15 배선 확인
2. 각 LED에 220Ω 직렬 저항 확인
3. LED 극성 확인
4. Orin이 `led_mode=1` 또는 `2`를 포함해 PLAY_START를 보내는지 확인

### Thonny에서 Ctrl-C로 중단되지 않음

정상 운용에서는 의도적으로 `micropython.kbd_intr(-1)`을 사용합니다.

정비하려면 GP16-GND DEV MODE로 부팅합니다.

### USB 장치는 보이지만 Orin과 통신되지 않음

- 충전 전용이 아닌 USB 데이터 케이블인지 확인
- Orin에서 Pico USB serial 장치가 생성됐는지 확인
- 포트 권한/선택은 Edge/Orin 측 설정을 확인
- 프로토콜 frame의 Magic이 `AUD0`인지 확인

---

## 17. 빌드 / 환경 변수 / 외부 서비스 / DB

MCU는 MicroPython script 방식이라 별도 build toolchain을 사용하지 않습니다.

| 항목 | MCU |
|---|---|
| Make / CMake | 사용 안 함 |
| pip package | 없음 |
| requirements.txt | 없음 |
| 환경 변수 | 없음 |
| 외부 API/SaaS | 없음 |
| 인증 계정/API key | 없음 |
| property/config 파일 | 없음 |
| DB | 없음 |
| DB dump | 해당 없음 |
| 네트워크 설정 | 없음 |
| UART baudrate | 해당 없음(USB CDC 사용) |

MCU가 외부 인터넷 서비스에 직접 접속하는 구조는 없습니다.

---

## 18. 최종 재현 체크리스트

- [ ] Raspberry Pi Pico(RP2040) 준비
- [ ] MicroPython v1.28.0 RPI_PICO 설치
- [ ] Thonny 5.0.0에서 Pico REPL 연결
- [ ] MAX98357A VIN을 VBUS(5V)에 연결
- [ ] MAX98357A BCLK/LRC/DIN을 GP0/GP1/GP2에 연결
- [ ] MAX98357A SD를 GP28에 연결
- [ ] GAIN은 미연결
- [ ] 3W 8Ω 스피커를 SPK+/SPK- 사이에 연결
- [ ] LED 2개를 GP14/GP15에 각각 220Ω 직렬 저항과 함께 연결
- [ ] GP16 DEV 점퍼는 정상 운용 시 제거
- [ ] `MCU/main.py`를 Pico의 `/main.py`로 저장
- [ ] 재부팅 후 LED OFF 확인
- [ ] Orin PING → READY 확인
- [ ] 일반 대화 → LED 고정 ON + 음성 확인
- [ ] 졸음 경고 → LED 빠른 점멸 + 음성 확인
- [ ] 음성 종료 → LED OFF + PLAY_DONE 확인
