# 인형 스피커(Pico) 오디오 이관 — 폰 완전 분리

작성 2026-08-06 · 대상 커밋 시점 테스트 279 통과

Orin의 모든 음성 출력을 폰에서 Raspberry Pi Pico → I2S → MAX98357A → 인형
스피커로 옮겼다. 이 문서는 최종 구조, 실측값, 그리고 도중에 잡은 결함 7개를
기록한다.

---

## 1. 최종 구조

```
서버(노트북)                        Orin                          출력
────────────                       ────                          ────
완성 WAV POST      ──▶ /edge-voice/reply ──▶ WarningAudioRouter ──▶ Pico
                                              │                    (인형)
스트리밍 PCM POST  ──▶ /edge-voice/stream/* ─▶ PhonePcmStreamHub ─┬─▶ PicoStreamSink ──▶ Pico
                                                                  └─▶ /ws/audio-stream ──▶ 폰(청크 차단)

캐시 WAV(level1~3) ─────────────────────────▶ WarningAudioRouter ──▶ Pico
```

출력 경로가 셋인데 세 개 모두 인형으로 모인다. 마이크는 처음부터 폰이 아니라
Orin의 USB 웹캠(Brio 100)이고 `edge2server/capture_stream.py`가 서버로 직접
스트리밍하므로 이관 대상이 아니다. Pico는 MAX98357A라 출력 전용이다.

### 켜고 끄기

```bash
export ILONA_PICO_STREAM=1        # 인형으로 출력 (기본 0)
export ILONA_PICO_MUTE_PHONE=1    # 폰 청크 차단 (기본 1)
```

재시작 없이 시연 중 전환:

```bash
curl -X POST "http://127.0.0.1:8000/api/orin/pico/stream?enabled=false"
```

인형이 안 잡히면(`available()` 거짓) 자동으로 폰으로 되돌아간다.

---

## 2. 실측 지연

| 항목 | 값 | 의미 |
|---|---|---|
| `first_audio_ms` | **3.4 ms** | PLAY_START → STARTED. 인형이 더하는 전부 |
| `send_ms` | 3,003 ms | 전송. **지연 아님** — 재생과 겹친다 |
| `play_done_ms` | 3,335 ms | 오디오 3,260 ms + 여유 60 ms + 오차 15 ms |
| TTS 첫 바이트 | 950~1,084 ms | 남은 실제 병목 (docs/27 3절) |

`send_ms`가 클립 길이에 가까운 것은 Pico가 I2S 실시간 속도(16 kHz/16 bit =
32 KB/s)로만 소비하고 `i2s.write()`가 블록해 그 역압이 USB로 올라오기 때문이다.
소리가 나면서 보내는 시간이라 대기가 아니다.

**스피커를 인형으로 옮기는 대가는 3.4 ms다.** 병목은 서버 TTS 첫 바이트에
그대로 남아 있고 인형은 거기에 아무것도 더하지 않는다.

---

## 3. 프로토콜

USB CDC 위의 `AUD0` 프레임: `magic(4) | command(1) | length(4) | payload`.

| 명령 | 값 | 용도 |
|---|---|---|
| PING | `0x81` | 생존 확인, `READY` 응답 |
| PLAY_START | `0x82` | `rate, channels, bits, total_bytes` |
| PCM_CHUNK | `0x83` | raw s16le |
| PLAY_END | `0x84` | `PLAY_DONE received/expected` 응답 |
| STOP | `0x85` | 즉시 중단 |
| SET_VOLUME | `0x86` | 예약 |

`0x01`~`0x06`을 쓰면 안 된다. MicroPython REPL 제어문자와 정면으로 겹쳐서
(`0x03` Ctrl-C 중단, `0x04` Ctrl-D 소프트 리부트) PCM 안의 그 바이트가 보드를
반복 리셋한다. 실측에서 PING이 `"raw REPL; CTRL-B to exit"`를 돌려줬다.

### `total_bytes = 0` = 길이 미선언

스트리밍은 총 길이를 미리 모른다. 펌웨어가 `PLAY_END` 시점의 수신량으로 재생
길이를 역산한다. 이 처리가 없으면 `total_ms`가 0이라 곧바로 `deinit`해서 클립
전체가 잘린다.

---

## 4. 도중에 잡은 결함

### 4.1 앰프가 무음 — GPIO 부동

`PLAY_DONE 104320/104320`이 바이트까지 맞는데 소리가 없었다. MAX98357A의 `SD`는
셧다운 **겸** 채널 선택 핀이다.

```
< 0.16 V        셧다운 → 무음
0.77 ~ 1.4 V    Right 채널만 → I2S.MONO는 좌측 슬롯이라 무음
> 1.4 V         Left 채널만 → 소리
```

RP2040은 리셋 시 모든 GPIO가 입력(하이임피던스)이라 `SD`(GP28) 전압이 부정해진다.
어느 쪽이든 무음이다. 부팅 시 HIGH로 구동하고 매 `PLAY_START`마다 재확정한다.

### 4.2 `first_audio_ms`가 1002 ms로 위조됨 + 오디오 0.94초 절단

`_read_ack`가 `serial.read(64)`로 읽고 있었다. pyserial의 `read(n)`은 **n바이트가
모이거나 포트 timeout까지 블록**한다. `STARTED\n`은 8바이트라 매번 1.0초를 꽉
기다렸다. 결과가 둘이다.

1. `first_audio_ms`가 실제 지연이 아니라 read timeout을 측정 (매번 1002/1003/1004
   — 실측값이 이렇게 붙지 않는다)
2. 청크 전송이 1.0초 늦게 시작되는데 펌웨어 시계는 `PLAY_START`에서 이미 돌아
   `finish()`가 오디오 끝을 0.94초 앞당겨 잘라냄

```
오디오 실제 재생   : t0+1.00s ────────────── t0+4.26s
finish()의 deinit  : t0+3.32s ┘
                              └─ 0.94초 절단 (3.26초 클립의 30%)
```

대기 중인 바이트만 읽도록 고쳤고(`in_waiting`, 없으면 `read(1)`), 더 근본적으로
**펌웨어의 재생 시계 기준을 `PLAY_START` → 첫 PCM 청크가 I2S에 실제로 들어간
순간**으로 옮겼다. 호스트가 얼마나 늦게 보내든 절단이 생기지 않는다.

### 4.3 PLAY_DONE 1.75초 지연

이전 구현이 버퍼 잔량을 `min(received, IBUF_BYTES)`로 추정했다. 40 KB보다 큰
클립에서는 항상 버퍼 전체를 골라 실제보다 늦은 `PLAY_DONE`을 보냈다(3.26초
클립에서 5.01초). `PLAY_DONE`이 개입 카운트 확정과 다음 관찰 창 시작을 몰아주므로
그 오차가 경고 사다리 전체를 늘린다. 재생 길이에서 경과 시간을 빼는 방식으로 바꿔
오차 15 ms.

### 4.4 서버는 스트리밍을 쓰지 않고 있었다

`ILONA_PCM_REPLY_ENABLED=1`, `ILONA_VOICE_TRANSPORT=stream`이 켜져 있어도 그것은
**Orin이 받아들일 준비가 됐다**는 뜻일 뿐이다. 어느 엔드포인트를 칠지는 서버가
정한다. 실측 로그에서 `phone_pcm_*` / `pcm_stream_*` 이벤트가 **0건**이고
`voice_reply_phone_queued`만 3건 있었다 — 서버는 완성 WAV를 보내고 있었다.

그래서 허브 구독(`PicoStreamSink`)만으로는 대화 응답이 인형으로 가지 않았다.
완성 WAV 경로(`publish_reply` → `phone_audio.publish`)를 라우터로 돌려야 했다.

서버가 `ILONA_TTS_STREAMING_MODE=3`으로 스트리밍을 켜면 허브 경로가 살아나고
docs/27 4절의 첫 재생 0.9초 단축이 인형에서도 유지된다. 두 경로 모두 준비돼 있다.

### 4.5 재생 경계 신호를 폰이 독점하고 있었다

경고 사다리의 시작과 끝이 **폰이 보내는 메시지**로만 발동했다.

```
audio_started  → start_action() / dynamic_playback_started()
audio_ended    → audio_ended() / dynamic_audio_ended() / conversation.reply_ended()
```

폰을 음소거하면 폰은 아무것도 재생하지 않으므로 이 신호를 낼 수 없다. 그대로
두면 개입이 영원히 확정되지 않는다. `_playback_started_lifecycle` /
`_playback_ended_lifecycle`로 뽑아내 폰과 인형이 **같은 구현**을 쓰게 했다. 각자
들고 있으면 한쪽만 조용히 낡는다.

소유권 규칙: `owns_playback() = enabled and mute_phone`. 재생을 잡은 쪽만 경계를
보고한다. 둘 다 보고하면 개입이 두 번 확정된다.

### 4.6 폰 0대면 경고를 아예 포기했다

`level_alert`는 `connected_clients <= 0`이면 `phone_audio_unavailable`로 경고를
버린다. 폰을 빼면 소리가 아예 없어진다. `WarningAudioRouter.status()`가 인형이
준비돼 있을 때 1을 보고하도록 했다.

라우터는 `PhoneAudioHub`의 `.status()`와 `.publish()` **둘만** 흉내낸다.
`level_alert`가 실제로 쓰는 것이 그 둘뿐이라 상태머신 코드는 한 줄도 안 바뀌었다.
이 가정이 깨지면 인형 경로가 조용히 망가지므로 테스트로 잠갔다
(`test_level_alert_touches_nothing_beyond_status_and_publish`).

### 4.7 재시작 스크립트가 호출자를 죽이거나 아무것도 못 죽였다

`pkill -f 'python .*orin_runtime.py'`는 **그 문자열을 포함한 다른 셸 명령까지**
매치해서 확인 명령을 같이 죽였다(exit 144). 앵커로 묶으니(`^...$`) 원래
프로세스가 절대경로, 스크립트가 상대경로로 띄워서 아무것도 못 죽였다
(`address already in use`, exit 3).

패턴 매칭을 버리고 **8000번 포트를 실제로 붙잡고 있는 프로세스**를 `ss`로 찾아
종료한다. 카메라와 직렬 포트가 풀릴 때까지 기다린다.

---

## 5. 스레드 모델

허브는 **HTTP 핸들러 스레드에서 구독자를 동기 호출**한다. 거기서 Pico에 직접
쓰면 역압으로 클립 길이만큼(실측 3초) 서버의 PCM POST가 막힌다. 폰 경로와 같은
모양으로 큐 + 전용 writer 스레드를 뒀다.

- `on_stream_event` / `play_wav_async`는 큐에 넣기만 하고 절대 블록하지 않는다
- 스트리밍과 경고 WAV가 **같은 큐**를 쓰므로 직렬 포트 경합이 없다
- 경고가 오면 진행 중인 대화 스트림을 먼저 abort (`preempted_by_warning`)
- 큐 넘침 → 스트림 통째로 포기. 조각을 이어 붙이면 끊긴 소리가 난다
- 15초간 청크가 없으면 스트림 만료. 직렬 잠금을 잡은 채 방치하면 다음 스트림과
  `/pico/test`까지 막힌다
- 재생 실패해도 `on_done`은 반드시 부른다. 안 부르면 사다리가 그 개입에 걸린다
- 리샘플링(32 k → 16 k)은 `ratecv` 상태를 청크 사이에 잇는다. 청크마다 새로
  시작하면 경계에서 딸깍거린다

---

## 6. 진단 엔드포인트

| 경로 | 검증 범위 |
|---|---|
| `GET /api/orin/pico` | 장치 해석, 권한, 연결, 스트림 상태 |
| `POST /api/orin/pico/test?level=N` | 하드웨어만 (완성 클립 직접 전송) |
| `POST /api/orin/pico/test-stream?level=N` | **허브 팬아웃 · 폰 억제 · 리샘플링 · writer 스레드 · total=0 전부** |
| `POST /api/orin/pico/stream?enabled=&mute_phone=` | 런타임 토글 |

`test-stream`이 실제 대화 음성이 지나갈 길과 같다. 하드웨어만 보는 `test`와
구분해서 쓴다.

---

## 7. 하드웨어 결선

| Pico | MAX98357A |
|---|---|
| GP0 | BCLK |
| GP1 | LRC |
| GP2 | DIN |
| GP28 | SD (셧다운 + 채널 선택 — **반드시 구동**) |
| 3V3 | VIN |
| GND | GND (공통 필수) |

`GAIN` 미연결 = 9 dB. GND에 물리면 12 dB. 스피커는 차동 출력이라 `+`/`-` 양쪽에
물려야 한다.

**GP16을 GND에 물리면 펌웨어가 실행되지 않는다.** Thonny로 접속해 코드를 고칠 때
쓴다. 이 탈출구가 없으면 `kbd_intr(-1)` 때문에 인터럽트가 안 걸려 전원을 뽑아야
한다.

---

## 8. 확인된 것 / 남은 것

확인:

- 인형에서 소리가 끝까지 남 (사용자 청취 확인)
- `first_audio_ms 3.4 ms`, `PLAY_DONE` 바이트 일치, 드레인 오차 15 ms
- 경고: `warning_audio_routed target=pico` → `pico_playback_started` →
  `warning_playback_finished completion_source=pico_play_done` →
  `level1_followup_listen_started`
- 완성 WAV 응답: `target=pico`, `delivered_clients=1`,
  `phone_audio_received` **없음**
- `test-stream` 전 구간 통과 (`streams_played=1`, `dropped_chunks=0`)

남은 것:

- 실제 졸음 트리거로 1차~3차 개입과 휴게소 안내를 인형에서 검증
  (지금까지는 `debug/level1-warning`과 직접 POST로만 확인)
- 서버가 스트리밍(`ILONA_TTS_STREAMING_MODE=3`)으로 전환되면 허브 경로 재검증
- 시스템 시계. RTC가 죽어 날짜가 되돌아간다. 오늘 두 번 물었다 — 인증서
  `notBefore`가 미래라 HTTPS 준비 실패, `ls -t`가 로그 디렉터리를 잘못 지목.
  실제 터미널에서 `sudo timedatectl set-ntp true`
