# 단계별 데모 경고 음성 적용

2026-07-31 수신한 32kHz mono PCM16 WAV 세 파일을 다음 안정 경로에 보존한다.

```text
assets/warnings/level1.wav
assets/warnings/level2.wav
assets/warnings/level3.wav
```

`LevelAlertCoordinator`는 경고 요청의 `level`에 맞는 파일을 선택한다.

```text
LEVEL_1 → ILONA_LEVEL1_WAV → level1.wav
LEVEL_2 → ILONA_LEVEL2_WAV → level2.wav
LEVEL_3 → ILONA_LEVEL3_WAV → level3.wav
```

표준 실행 스크립트가 위 환경 변수를 기본 설정하며 외부 환경 변수로 파일을
교체할 수 있다. 레벨 상승 시 기존 휴대폰 음성을 선점한다. Level 1·2·3 모두
경고가 실제로 끝난 뒤 강제 LISTEN을 시작하며, 최초 발화는 최대 6초 동안
기다린다. 발화가 시작된 뒤에만 100ms soft / 총 600ms hard endpoint가 적용된다.

15초 경고 쿨다운은 같은 단계의 반복 경고에만 적용한다. 직전 경고 재생이 이미
끝났더라도 더 높은 Level 요청은 쿨다운을 우회해 즉시 재생한다. 휴대폰 오디오
WebSocket 연결·해제는 각각 `phone_audio_websocket_connected`,
`phone_audio_websocket_disconnected`로 남겨 팝업 표시와 실제 재생 가능
상태를 분리해 추적한다. 위험도가 Level 0으로 돌아오면 이전 경고 팝업도
자동으로 닫힌다.

실행 중 매핑은 `GET /api/orin/status`의
`level1_alert.wav_paths`에서 파일별 존재 여부까지 확인할 수 있다.
