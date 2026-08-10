# 앱 전달: 휴게소 안내는 오디오를 기다리지 말고 바로 띄워라

작성 2026-08-06 · 대상 이벤트 `rest_stop_guidance_started`

## 한 줄 요약

**음성 출력이 폰에서 인형 스피커(Pico)로 옮겨졌다. 앱은 이제 오디오 이벤트를 하나도
받지 않는다.** `rest_stop_guidance_started`를 받는 즉시 네이버지도 인텐트를 띄워라.
"음성 다 듣고"는 Orin이 이벤트를 쏘는 시점에 이미 보장되어 있다.

## 왜 지금 안 뜨는가

앱이 오디오 재생 완료(`audio_ended` / `phone_audio_ended`)를 기다린 뒤 인텐트를
띄우는 구조라면, 그 신호는 **영원히 오지 않는다.**

실측 2026-08-06 18:24 런 집계:

```
warning_audio_routed              5    <- 전부 인형으로 라우팅
pico_playback_started             5
pico_playback_ended               5
phone_audio_websocket_connected   4    <- 폰은 /ws/audio에 붙어 있었다
phone_audio_received              0    <- 받은 것은 0
phone_audio_started               0
phone_audio_ended                 0
```

폰은 소켓에 붙어서 아무것도 받지 않는다. `/ws/audio`의 완성 WAV와
`/ws/audio-stream`의 PCM 청크 모두 인형으로 돌아갔다.

테스트 버튼이 정상 동작하는 것이 이 진단과 일치한다 - 그 경로에는 오디오가 없다.

## Orin이 언제 쏘는가 (실측)

```
18:24:23.995  pico_playback_started       audio_event_id=347   인형이 말하기 시작
18:24:28.710  pico_wav_finished           PLAY_DONE 바이트 일치  인형 재생 완료
18:24:28.714  pico_playback_ended         audio_event_id=347
18:24:28.715  warning_playback_finished   completion_source=pico_dynamic_play_done
18:24:28.717  rest_stop_guidance_started                        <- 7ms 후
```

Pico의 `PLAY_DONE`이 개입 완료(`complete_action`)를 몰아주고, 그 안에서
`rest_stop_guidance_started`가 발행된다. **인형이 문장을 끝까지 말한 뒤 7ms에
이벤트가 나간다.** 앱이 추가로 기다릴 것이 없다.

`completion_source`로 어느 장치가 확정했는지 구분된다:

| 값 | 뜻 |
|---|---|
| `pico_play_done` / `pico_dynamic_play_done` | 인형이 재생을 끝냈다 (현재 구성) |
| `phone_audio_ended` / `phone_dynamic_audio_ended` | 폰이 재생을 끝냈다 (폴백 구성) |
| `duration_fallback` | 양쪽 보고가 없어 타이머로 확정했다 |

## 페이로드

`/ws/orin`에서 `{"type": "event", "event": {...}}`로 받는다. 필터 없이 모든 이벤트가
나가므로 `event.type`으로 골라내면 된다.

```json
{
  "type": "rest_stop_guidance_started",
  "intervention_index": 3,
  "required_action": "STRONG_REST_RECOMMENDATION",
  "navigation": {
    "allowed": true,
    "name": "기흥(부산)휴게소",
    "spoken_name": "기흥복합휴게소",
    "latitude": 37.235102,
    "longitude": 127.105204,
    "eta_min": 15.0,
    "stale_override": true,
    "snapshot_age_sec": 2086.0
  },
  "rest_area": { "...": "..." }
}
```

- **`navigation.allowed`를 반드시 확인해라.** `false`면 `name`과 좌표가 **아예
  없다**. 잘못된 목적지로 안내할 수단 자체를 없애려고 그렇게 만들었다.
  `blocked_reason`이 이유를 담는다 (`direction_not_confirmed`,
  `stale_recommendation`, `unavailable`, `coordinates_missing` 등).
- **지도 검색에는 `name`을 써라.** 방향이 괄호로 명시된 이름이다. 고속도로 휴게소는
  방향별 별개 POI라서 `spoken_name`(`기흥복합휴게소`)으로 검색하면 반대편이 나올 수
  있다. `spoken_name`은 TTS 전용이다 - 괄호를 "기흥 부산 휴게소"로 읽어 어색해진다.
- `stale_override: true`는 EC2가 stale로 표시한 추천을 방향 확인 조건 아래 통과시킨
  건이라는 표시다. 앱 동작은 같다.

## ACK

```json
{"type": "rest_stop_guidance_ack",
 "guidance_id": "<받은 값 그대로>",
 "launched": true,
 "reason": "success"}
```

**인텐트를 던진 것이 아니라 실제로 지도가 떴는지를 보고해라.** `launched: false`면
`reason`에 실패 사유를 담아라 (`activity_not_found`, `no_permission`,
`screen_locked` 등). Orin은 이것을 `rest_stop_guidance_launched` /
`rest_stop_guidance_launch_failed`로 기록한다.

지금까지 ACK가 한 번도 오지 않아 "앱이 이벤트를 못 받았다"와 "받고도 못 띄웠다"를
구분할 수 없었다.

## Orin 쪽 진단 (2026-08-06 추가)

`rest_stop_guidance_started` 직후 발행 시점의 구독자 수를 남긴다:

```json
{"type": "rest_stop_guidance_dispatched",
 "orin_ws_clients": 2,
 "navigation_allowed": true,
 "blocked_reason": null}
```

이것으로 세 갈래가 갈라진다:

| `dispatched` | `ack` | 결론 |
|---|---|---|
| `orin_ws_clients: 0` | 없음 | 앱 미연결. 이벤트가 나갈 곳이 없었다 |
| `orin_ws_clients >= 1` | 없음 | 앱이 받고도 안 띄웠다 (앱 내부) |
| 무관 | `launched: false` | 인텐트 실패, `reason` 참조 |

`orin_websocket_connected` / `orin_websocket_disconnected` / `app_bridge_reported`에
`timestamp`를 추가했다. 이전에는 없어서 "이벤트가 나갈 때 앱이 붙어 있었나"를
시간축에서 확인할 수 없었다.

## 확인된 주의점

- **`/ws/orin` 연결이 자주 끊긴다.** 한 런에서 28회 연결 / 28회 끊김을 관측했다.
  끊긴 순간 발행된 이벤트는 그 클라이언트에 도달하지 않는다. 재연결 시 마지막
  안내를 다시 요청할 수단이 없으므로, 연결 안정성이 곧 안내 성공률이다.
- 이벤트 큐는 연결당 100개이고 가득 차면 **가장 오래된 것을 버린다**. 앱이 읽기를
  늦추면 안내 이벤트가 조용히 사라질 수 있다. 받는 즉시 처리해라.
- 세션당 `rest_stop_guidance_started`는 **1회만** 발행된다 (3차 개입 시점,
  `rest_stop_guidance_index = 3`). 4차 이후 개입에서는 다시 오지 않는다.

## 폰으로 되돌리려면

시연 중 재시작 없이 전환할 수 있다.

```bash
curl -X POST "http://127.0.0.1:8000/api/orin/pico/stream?enabled=false"
```

그러면 오디오가 폰으로 돌아가고 `completion_source`도 `phone_*`으로 바뀐다.
앱이 오디오를 기다리지 않는 구조로 바꿔두면 두 구성 모두에서 동작한다.
