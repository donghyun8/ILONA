# 시스템 구조 및 MediaPipe 파이프라인

본 프로젝트는 React(Vite) 프론트엔드와 FastAPI 백엔드가 분리된 구조를 가지며, 백엔드에서 비전 AI 처리(MediaPipe)를 전담합니다.

## 1. 전체 시스템 아키텍처

```mermaid
graph TD
    A[Webcam] -->|Frames| B(FastAPI Backend)
    B -->|Process| C[MediaPipe Face & Hand Mesh]
    C -->|Landmarks| D[Drowsiness Detector]
    D -->|Drowsy Ratio & Level| E[Rule Based Logic]
    
    B -->|MJPEG Video Stream| F[React Frontend]
    E -->|WebSocket JSON State| F
    F -->|UI Rendering & Alerts| G[User]

    I[휴대폰 GPS] -->|1초 전달| K[Orin Location Forwarder]
    K -->|1초 POST| J[Application Server]
    J -->|최근 15초 위치·방향 판단| F
    
    H[Calibration] -->|Baseline Data| E
```

- **백엔드 (FastAPI)**: 카메라 프레임을 읽어 MediaPipe에 전달하고, 추출된 랜드마크를 기반으로 졸음 알고리즘을 수행합니다. 최종 비디오 프레임과 분석 상태를 프론트엔드에 스트리밍합니다.
- **프론트엔드 (React)**: 백엔드에서 전송하는 실시간 상태(JSON)와 영상(MJPEG)을 렌더링하고, 졸음 단계(Level 1~3)에 따라 시각/청각 알림을 발생시킵니다.
- **GPS 위치 연동**: 휴대폰 GPS를 Orin이 받아 1초마다 애플리케이션 서버로
  전달합니다. 서버가 최근 15초 좌표를 누적해 위치와 진행 방향을 판단합니다.
  GPS 서버 장애는 졸음 분석과 로컬 경고에 영향을 주지 않습니다. 상세 계약은
  `docs/12_gps_location_integration_20260731.md`를 따릅니다.

---

## 2. MediaPipe 파이프라인 구조

### 2.1. Face Mesh Detector
- **역할**: 얼굴 영역의 478개 랜드마크(3D 좌표)를 추출하여 눈 크기(EAR), 입 크기(MAR), 머리 각도(Pitch, Yaw)를 계산합니다.
- **특징**: `FaceLandmarkerOptions`를 통해 출력 변환 행렬(`output_facial_transformation_matrixes`)을 받아 고개 각도 추정을 매우 정교하게 수행합니다.

### 2.2. Hand Mesh Detector
- **역할**: 21개의 손 관절 랜드마크를 추출하여 얼굴 부위(눈, 입)를 손으로 가렸는지(Hand Occlusion) 검사합니다.
- **최적화**: 무거운 연산을 피하기 위해 2프레임당 1회씩만 추론을 수행하여 백엔드 루프의 병목 현상을 방지합니다.

### 2.3. 가림(Occlusion) 처리
- **공간적 분석**: 이마 픽셀의 밝기와 눈/입 픽셀의 밝기(Mean) 및 선명도(Sharpness)를 비교합니다.
- **시계열 색상(Temporal Color Baseline)**: 캘리브레이션 단계에서 사용자의 실제 피부색을 저장해두고, 모니터링 시 색상 비율(Chromaticity)이 15% 이상 달라지면 피부가 아닌 물체(노란 박스, 파란 마스크 등)로 간주하여 가림으로 판단합니다.

---

## 3. 작동 모드 (Mode)

1. **캘리브레이션 (Calibration)**
   - 앱이 처음 실행될 때(또는 사용자가 재캘리브레이션을 요청할 때) 진입합니다.
   - 평상시 상태의 눈 크기, 입 크기, 피부색, 기본 머리 각도(정면)를 수집하여 기준점(Baseline)으로 삼습니다.
2. **모니터링 (Monitoring)**
   - 주행 중인 상황을 가정한 메인 감지 모드입니다. 캘리브레이션에서 얻은 기준점 대비 현재 상태를 지속적으로 평가하여 피로도를 누적시킵니다.
   - 차량 속도가 일정 수준 이하(정차)로 떨어지면, 랜드마크는 계속 추출하지만 피로도 누적을 일시 중지합니다.
