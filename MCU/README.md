# 1LONA MCU Firmware

1LONA 졸음운전 프로젝트의 인형 음성 출력용 MCU 펌웨어입니다.

## 구성

- MCU: Raspberry Pi Pico (RP2040)
- Audio AMP: MAX98357A I2S Class-D amplifier module
- Speaker: 3W / 8Ω
- LED: 2개, 각 220Ω 직렬 저항
- Host: NVIDIA Jetson Orin Nano
- Host ↔ Pico: USB CDC
- Pico ↔ AMP: I2S

## 재현 기준

- MicroPython: **v1.28.0 / Raspberry Pi Pico (RPI_PICO)**
- Thonny: **5.0.0**
- 서비스 PCM: **16 kHz / signed PCM16 little-endian / mono**

MicroPython은 인터프리터이므로 별도의 프로젝트 빌드 과정, Makefile, CMake,
`requirements.txt`, Python package 설치가 없습니다.

Pico에 MicroPython v1.28.0 UF2를 설치한 후 이 폴더의 `main.py`를
Pico 내부 파일시스템의 루트 `/main.py`로 저장하면 배포가 완료됩니다.

상세 배선, 설치, 프로토콜, 검증 방법은 다음 문서를 참고합니다.

- `exec/MCU/MCU_PORTING_MANUAL.md`

Orin 측 USB 오디오 프로토콜 구현은 Edge/Orin 소스의
`src/orin/pico_audio.py`와 맞춰야 합니다.
