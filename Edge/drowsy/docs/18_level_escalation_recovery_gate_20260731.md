# 최초 트리거와 경고 후 단계 상승 분리

> 이 문서는 2026-07-31 당시 구조의 기록이다. 2026-08-04부터 Level 상승과
> `risk_streak`는 사용하지 않으며, 독립 4초 구간과 실제 경고 횟수를 사용하는
> `docs/22_drowsiness_management_session_20260804.md`가 현재 운영 기준이다.

## 2026-08-03 적용 구조

모델의 장기 `escalation_level`을 시스템 액션 레벨로 그대로 복사하지 않는다.

```text
유효한 졸음 신호 M-of-N 또는 3초 눈 감김
→ 항상 Level 1 경고
→ 경고 WAV 끝까지 재생
→ 경고 종료 후 새 유효 detector frame을 3초마다 관찰
→ 미회복 비율이 높을 때만 정확히 +1
→ 하향은 현재 단계의 30초 회복 관찰을 통과할 때만 한 단계씩 수행
```

모델이 처음부터 Level 2/3을 출력하거나 경고 재생 중 더 높은 값을 출력해도
시스템 레벨은 즉시 뛰지 않는다. Level 2와 Level 3은 각 단계 경고가 끝난 뒤
별도의 post-warning 관찰 결과로만 진입한다.

이 정책은 데모에서 단계별 개입과 회복 관찰이 보이도록 선택한 것이다. 실제 차량
안전 제품으로 전환할 때는 충돌 위험과 같은 별도 emergency 신호만 이 경로를
우회하도록 독립 설계해야 한다.

## 최초 트리거

- 최근 2초의 **새롭고 유효한** detector frame만 사용
- 최소 4개, rolling window의 추론 간격 여유를 고려해 첫 표본부터 마지막 표본까지 최소 1.5초
- 의미 있는 졸음 표본 65% 이상
- 수락 레벨은 모델 severity와 무관하게 Level 1
- 연속 눈 감김 3초는 M-of-N 대기만 생략하고 역시 Level 1
- 회복 확정 후 5초 동안 재진입 방지

`_decision_monotonic_ns`가 같은 supervisor 중복 poll은 한 프레임으로만 센다.

## 경고 후 관찰: 상승과 회복을 분리

관찰은 `warning_playback_started`가 아니라
`warning_playback_finished` 이후부터 시작한다.

- 3초 이상인 독립 관찰창을 반복
- 최소 10개 유효 detector frame
- 얼굴 미검출·저품질 프레임은 분자와 분모 모두에서 제외한다. 마지막 유효
  프레임 뒤 1.5초를 넘겨 다시 검출되면 기존 짧은 상승창과 긴 회복창을 모두
  폐기하고 새 유효 프레임부터 다시 수집한다.
- 짧은 졸음 evidence: 눈 감김 0.5초 이상, PERCLOS 0.20 이상, 하품,
  고개 숙임, 지속 주시 이탈, 눈 가림 중 고개 떨굼
- `brow_furrowing`과 `forecasted_perclos_high`는 진단값일 뿐 단독 경고 evidence가 아님

판정:

| 3초 창의 졸음 evidence 비율 | 결과 |
|---:|---|
| 60% 이상 | 미회복, 정확히 한 단계 상승 후 해당 단계 경고 |
| 60% 미만 | 현재 단계 유지 후 즉시 다음 3초 창 관찰 |

상승 판정은 현재 단계가 유지되는 동안 계속 반복된다. 따라서 Level 1에서
미회복이면 3초 창으로 Level 2를, Level 2에서도 미회복이면 같은 방식으로
Level 3을 판정한다.

### 대화 중 보호 게이트

실제 운전자 발화·STT·응답 재생이 확인된 뒤 12초 동안은 대화가 진행 중인
것으로 본다. 이 시간은 단순 LISTEN 진입만으로 시작되지 않고, 실제 음성
활동에서만 갱신된다.

- 일반 PERCLOS·하품·고개 숙임·주시 이탈은 다음 단계 상향 근거에서 제외
- 연속 눈 감김 2초 이상만 졸음 evidence로 사용
- 이 엄격 evidence가 3초 창의 80% 이상일 때만 한 단계 상승
- 연속 눈 감김 3초 이상은 즉시 한 단계 상승하는 안전 예외

따라서 대화를 하며 눈을 뜨고 반응하는 운전자는 기존 지표의 순간 흔들림으로
경고가 상향되지 않는다. 단, 대화 중에도 명확한 눈 감김은 안전상 무시하지
않는다.

하향은 별도 30초 회복 창으로만 판단한다. 경고 재생 종료 후부터 유효 프레임을
30초 동안 누적하고, 최소 60개 유효 표본 중 졸음 evidence가 25% 이하(안전 75%
이상)일 때 한 단계만 내린다.

```text
Level 1 → Level 0
Level 2 → Level 1
Level 3 → Level 2
```

하향 시 새 경고·팝업·음성은 발생하지 않는다. 회복 비율이 부족하거나 유효 표본이
부족하면 현재 단계를 유지하고, 다음 30초 회복 창을 새로 시작한다. Level 3에서
미회복이어도 Level 3을 유지하며 동일 팝업·경고음을 반복 생성하지 않는다.

각 단계의 경고가 실제 재생 종료되면 강제 LISTEN을 열어 최초 발화를 최대
6초 기다린다. 따라서 Level 2·3으로 상승한 경우에도 운전자는 시동어 없이
즉시 답변할 수 있다.

## 얼굴 미검출 분리

`face_not_detected`는 센서 상태 `NO_FACE`로만 기록한다. 장기 졸음 EMA와
모델 Level 3을 누적하지 않으며, post-warning 비율에도 넣지 않는다.

얼굴 검출 ROI는 전체 프레임 `[0, 0, 1, 1]`을 기본으로 사용한다. full-frame
fallback이 찾은 얼굴을 ROI 중심 위치 때문에 폐기하지 않는다. 검출 복귀는
0.35초 연속 검출 후 확정하고, 검출 손실은 3초 grace 후 확정한다.

## 로그와 상태 확인

실행별 `intervention_events.jsonl`:

- `model_level_changed`: 모델 장기 Level 변경
- `system_level_accepted`: 실제 액션 Level 변경과 사유
- `warning_action_started`, `warning_action_finished`
- `recovery_observe_started`: 경고 종료 후 관찰 시작
- `recovery_metric`: 유효 표본 수, 졸음 표본 수와 현재 비율
- `recovery_observation_reset`: 미검출·저품질로 유효 프레임 공백이 길어
  기존 관찰창을 폐기한 사유와 표본 수
- `recovery_candidate`: 안전 창 연속 횟수
- `recovery_decided`: `NOT_RECOVERED`, `INCONCLUSIVE`, `RECOVERED_TEMPORARILY`

`GET /api/orin/status`의 `control.debounce`와 `control.post_warning`에서 현재
임계값, 표본 수, 관찰 span과 직전 판정값을 확인한다.

## 설정

```yaml
debounce_window_sec: 2.0
debounce_ratio: 0.65
min_valid_samples: 4
debounce_min_span_sec: 1.5
post_warning_window_sec: 3.0
post_warning_min_valid_samples: 10
post_warning_escalate_ratio: 0.60
post_warning_max_valid_gap_sec: 1.5
conversation_escalation_enabled: true
conversation_eye_closed_sec: 2.0
conversation_critical_eye_closed_sec: 3.0
conversation_escalate_ratio: 0.80
conversation_activity_hold_sec: 12.0
level_hold_sec: 30.0
level_recovery_min_valid_samples: 60
post_warning_recover_ratio: 0.25
post_warning_eye_closed_sec: 0.50
post_warning_perclos_threshold: 0.20
reentry_cooldown_sec: 5.0
```
