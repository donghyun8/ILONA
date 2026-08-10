# 회복 팝업 억제와 경부고속도로 GPS 데모

## 회복 시 팝업 억제

프론트는 기존에 `detector.escalation_level`을 화면 위험 레벨로 사용했다.
얼굴 미검출이나 품질 저하로 프레임 레벨이 순간 0이 되면 프론트의 경고
상승 이력이 초기화됐고, 이후 남아 있던 낮은 위험 레벨을 새로운 상승으로
오인할 수 있었다.

화면 경고 기준을 `control.accepted_level`로 변경했다. 따라서:

- Level 3 → Level 1 또는 Level 2 → Level 1 회복 하향 시 새 팝업 없음
- 얼굴 미검출 프레임 때문에 경고 이력이 초기화되지 않음
- Level 0까지 정상 복귀한 뒤 실제로 다시 Level 1이 수락될 때만 새 팝업
- 경고 WAV 역시 기존처럼 `warning_action_requested` 상승 이벤트에서만 재생

## GPS 데모

메인·대시보드의 `졸음쉼터 테스트` 버튼은 다음 순서로 동작한다.

1. 경부고속도로 기흥휴게소 진입 전 남행 테스트 시작
2. 약 315m 구간의 좌표 16개를 1초 간격으로 외부 서버에 POST
3. 버튼에 `경부고속도로 n/16` 진행률 표시
4. 서버가 최근 15초 위치로 진행 방향 판단
5. 시뮬레이션 완료 후 추천 API GET
6. 추천 장소가 있으면 내비게이션 화면으로 이동

경로는 OpenStreetMap 경부고속도로 남행 way `326869083`의 좌표를 기준으로
고정했으므로 실행 시 외부 지도 API는 필요하지 않다. 테스트 중 들어오는
휴대폰 실 GPS는 경로를 오염시키지 않도록 보류하며 완료 후 자동 복귀한다.

로그:

- `location_test_route_started`
- `location_sample_received` (`source=test:gyeongbu_southbound`)
- `location_forward_success` 또는 `location_forward_failed`
- `rest_area_recommendations_received`
- `location_test_route_finished`
