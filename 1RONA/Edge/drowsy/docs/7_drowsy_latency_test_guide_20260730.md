# 졸음 모델 지연 측정·비교 실행 가이드

## 현재 확인된 결과

실제 Jetson Orin과 Brio 100 `/dev/video0`에서 변경 전·후를 각각 워밍업
30프레임, 측정 300프레임으로 실행했다.

| 지표 | 변경 전 | 변경 후 | 차이 |
|---|---:|---:|---:|
| 실제 루프 FPS | 29.905 | 29.909 | +0.004 |
| 얼굴 추론 평균 | 20.594 ms | 20.614 ms | +0.020 ms |
| 얼굴 추론 p95 | 21.556 ms | 21.510 ms | -0.046 ms |
| 판정 전체 평균 | 22.020 ms | 22.083 ms | +0.063 ms |
| 판정 전체 p95 | 23.067 ms | 23.074 ms | +0.007 ms |
| 규칙 판정 평균 | 0.281 ms | 0.294 ms | +0.013 ms |

처리 지연 회귀는 관찰되지 않았고 약 30 FPS를 유지했다. 다만 측정 당시
카메라 앞에 얼굴이 없어 양쪽 모두 얼굴 검출률이 0이었다. 따라서 위 결과는
카메라·MediaPipe·얼굴 없음 상태의 성능 비교이며, 새 가림 판정의 실측 합격
결과로 사용하면 안 된다.

통합 런타임 간이 테스트에서는 다음을 확인했다.

- MediaPipe `0.10.14` 로딩 정상
- Brio 100 `/dev/video0`, `/dev/video1` 인식
- FastAPI 및 `/api/health`, `/api/orin/status`, `/api/orin/performance` 정상
- `detector_running=true`, `detector_error=null`
- 얼굴이 없어서 캘리브레이션 첫 단계에서 정상 대기

## 1. 변경 후 단독 성능 측정

카메라 정면에 사람이 앉아 얼굴이 계속 보이는 상태에서 실행한다.

```bash
cd /home/orin/ilona-drowsy

export ILONA_CAMERA_SOURCE=0
export DROWSY_BENCHMARK_FRAMES=300
export DROWSY_BENCHMARK_WARMUP=30
export DROWSY_BENCHMARK_HAND_EVERY=0
export DROWSY_BENCHMARK_MIN_FACE_RATIO=0.8

./run_drowsy_benchmark.sh
```

마지막에 출력되는 디렉터리에 다음 파일이 생성된다.

- `summary.json`: 평균, p50, p95, p99, 최대 지연
- `frames.jsonl`: 프레임별 지연, 졸음 상태, 가림 진단값
- `stdout.log`, `stderr.log`: 실행 출력과 오류
- `environment.txt`: 실행 설정 및 종료 코드
- `source_sha256.txt`: 측정 당시 코드·설정 체크섬

얼굴 검출률이 80% 미만이면 종료 코드 2로 실패 처리한다.

## 2. 변경 전·후 비교

변경 전 코드는 다음 전달본에 보존돼 있다.

```text
/home/orin/transfer_level1_voice_20260730/ilona-drowsy
```

먼저 변경 전을 측정한다.

```bash
cd /home/orin/transfer_level1_voice_20260730/ilona-drowsy
mkdir -p /home/orin/ilona-drowsy/logs/drowsy_compare_manual

/home/orin/ilona-drowsy/.venv/bin/python benchmark_orin_pipeline.py \
  --source 0 \
  --frames 300 \
  --warmup 30 \
  --hand-every 0 \
  --json-out /home/orin/ilona-drowsy/logs/drowsy_compare_manual/baseline.json
```

카메라 위치와 사람이 그대로인 상태에서 변경 후를 측정한다.

```bash
cd /home/orin/ilona-drowsy

.venv/bin/python benchmark_orin_pipeline.py \
  --source 0 \
  --frames 300 \
  --warmup 30 \
  --hand-every 0 \
  --min-face-ratio 0.8 \
  --json-out logs/drowsy_compare_manual/candidate.json \
  --jsonl-out logs/drowsy_compare_manual/candidate_frames.jsonl
```

비교 보고서를 생성한다.

```bash
.venv/bin/python compare_drowsy_benchmarks.py \
  logs/drowsy_compare_manual/baseline.json \
  logs/drowsy_compare_manual/candidate.json \
  --json-out logs/drowsy_compare_manual/comparison.json
```

`comparison.json`의 `verdict.valid_face_sample=true`이고
`verdict.latency_regression=false`인지 확인한다.

## 3. 통합 런타임 간이 테스트

음성 프로세스와 원격 음성 연결을 비활성화하고 카메라·졸음 감지·API만 확인한다.

```bash
cd /home/orin/ilona-drowsy
ILONA_CAMERA_SOURCE=0 ./smoke_test_orin_runtime.sh
```

출력된 로그 디렉터리에서 다음을 확인한다.

```bash
jq . health.json
jq . health_after.json
jq . orin_performance_after.json
cat runtime_stderr.log
```

정상 기준:

- `detector_running`: `true`
- `detector_error`: `null`
- 캘리브레이션 이후 `mode`: `monitoring`
- `status_ready`: `true`
- `pipeline.stages.face_inference.count`: 1 이상

테스트 스크립트는 자신이 시작한 런타임만 종료한다.

## 4. 합성 스모크 테스트

얼굴이 없는 환경에서 새 가림 진단 반환값과 상태 필드의 연결만 확인한다.

```bash
cd /home/orin/ilona-drowsy
.venv/bin/python smoke_test_drowsy_model.py
```

이 테스트는 실사용 정확도를 평가하지 않는다.

## 5. 장시간 추적

10분 측정 예:

```bash
cd /home/orin/ilona-drowsy

DROWSY_BENCHMARK_FRAMES=18000 \
DROWSY_BENCHMARK_WARMUP=60 \
DROWSY_BENCHMARK_MIN_FACE_RATIO=0.8 \
ILONA_CAMERA_SOURCE=0 \
./run_drowsy_benchmark.sh
```

`frames.jsonl`에서 특정 레벨이나 가림 판정을 찾는다.

```bash
jq -c 'select(.status.escalation_level > 0)' frames.jsonl
jq -c 'select(.status.eyes_occluded or .status.mouth_occluded)' frames.jsonl
jq -r '.timings_ms.decision_total' frames.jsonl | sort -n | tail
```

## 6. 현재 로그

- 변경 전 요약:
  `logs/drowsy_compare_20260730/baseline_summary.json`
- 변경 후 요약:
  `logs/drowsy_benchmark_20260730_candidate/summary.json`
- 변경 후 프레임별 로그:
  `logs/drowsy_benchmark_20260730_candidate/frames.jsonl`
- 비교 결과:
  `logs/drowsy_compare_20260730/comparison.json`
- 합성 테스트:
  `logs/drowsy_compare_20260730/smoke_test.json`
- 통합 런타임 테스트:
  `logs/drowsy_runtime_20260730_current`
