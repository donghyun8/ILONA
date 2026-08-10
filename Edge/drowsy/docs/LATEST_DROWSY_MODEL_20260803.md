# 최신 졸음 모델 교체 기록 (2026-08-03)

## 수신본

- 원본: `/home/orin/model_inbox/jetson_setup`
- 유형: MediaPipe FaceLandmarker + rule-based 졸음 판정 패키지
- FaceLandmarker SHA-256: `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`
- 기존 FaceLandmarker와 해시가 같으므로 바이너리 가중치는 덮어쓰지 않았다.

## 반영한 모델 로직

- 캘리브레이션 EAR-머리각도 곡면을 ridge 회귀로 안정화
- 깜빡임 이상치를 제외하고 캘리브레이션 곡면 적합
- 캘리브레이션 관측 범위 밖 EAR 곡면 외삽 차단
- 위·아래 pitch와 좌·우 yaw에서 신뢰 불가 구간 분리
- 2.5초 이상 전방 주시 이탈을 Level 2 신호로 추가
- 조명 정규화 밝기·색도·선명도를 사용한 눈/입 가림 판정
- 좌우 눈을 따로 측정해 카메라에 더 정면인 눈을 대표값으로 사용
- 가림 판정에 1초 비율 히스테리시스 적용
- 전체 프레임 얼굴 검출을 기본으로 사용하고 fallback 얼굴의 ROI 위치 폐기 제거
- 얼굴 검출 복귀 0.35초 / 손실 3초의 비대칭 히스테리시스
- 얼굴 미검출을 졸음 Level 3·장기 EMA에서 분리
- 최초 트리거는 Level 1, 후속 단계는 경고 종료 후 4초 frame 비율로만 +1
- 단일 눈썹 임계·FPS 의존 PERCLOS forecast의 단독 경고 트리거 제거

## 통합본에서 유지한 기능

- 비동기 Hand Landmarker 기반 손 가림 보조 판정
- `drowsy_gru.onnx`, Hand Landmarker와 학습 관련 파일
- Orin intervention/action/recovery 상태머신
- 로컬 경고음, 음성 Streaming, GPS, HTTPS와 휴대폰 프론트
- 기존 상태 필드 `head_roll_deg` 및 품질 게이트 진단 필드

## 변경 파일

- `src/drowsy/metrics.py`
- `src/drowsy/calibration.py`
- `src/drowsy/rule_based.py`
- `src/drowsy/landmarks.py`
- `dashboard_server.py`
- `config/config.yaml`
- `tests/test_drowsy_model_upgrade.py`

## 검증

- 모델 smoke test: 성공, 합성 추론 구간 약 13ms
- 신규 모델 회귀 테스트: 4/4 성공
- 전체 통합 테스트: 101/101 성공
- MediaPipe import: PortAudio 불필요 import 차단 후 약 2.3초
- 실제 Orin: FaceLandmarker 생성, `/dev/video0` 열기, HTTPS health 정상
- 실행 PID: `291569`
- 실행 로그: `logs/drowsy_phone_test/runs/20260803_132552`

사용자 얼굴을 이용한 캘리브레이션과 실제 눈감음·고개 회전 시연 검증은 HTTPS 화면에서
세션을 시작한 뒤 수행한다.

## 롤백

교체 전 파일 전체 백업:

`backups/model_before_20260803_103000.tar.gz`

SHA-256:

`9702dec52bb61fb808ba4500638aaec86cb94dd2a66ffa21b22eb0173ce07731`
