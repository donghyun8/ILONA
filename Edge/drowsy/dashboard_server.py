from __future__ import annotations

"""
================================================================================
[AI Eye Drowsiness Detection System - dashboard_server.py]
================================================================================

[설명]
프론트엔드(React)와 통신하여 실시간 카메라 스트리밍 및 졸음 판단 결과를 전달하는 백엔드 서버(FastAPI)입니다.

[주요 기능]
1. 카메라 프레임 확보 및 MediaPipe 추론 결과 통합\n2. MJPEG 형식으로 비디오 스트리밍 (/api/video_feed)\n3. WebSocket을 이용한 실시간 상태 브로드캐스팅 (/ws/state)

[사용 방법 / 세팅 시 주의사항]
1. Python 가상환경에서 `pip install -r requirements.txt` 실행\n2. `python dashboard_server.py` 로 실행 (기본 8000포트)\n3. 서버가 켜지면 캘리브레이션부터 시작되며, 이후 백그라운드 스레드에서 감지 루프가 계속 동작합니다.
================================================================================
"""

"""dashboard/(React) 프론트에 실시간 졸음 감지 결과 + 웹캠 스트림을 제공하는 FastAPI 백엔드.

demo_webcam_rule_based.py와 같은 감지 로직(캘리브레이션 -> RuleBasedDrowsinessDetector)을
쓰지만, cv2.imshow 대신 웹캠 프레임은 MJPEG로, 판정 결과는 WebSocket JSON으로 내보낸다.
카메라 읽기/감지는 백그라운드 스레드 하나에서 계속 돌고(cv2 하드웨어 자원은 스레드 밖에서
안전하게 공유하기 어려움), API 핸들러들은 스레드가 갱신하는 공유 상태를 락으로 보호해 읽기만
한다.

주행 속도: 아직 차량 속도 센서가 없어서, /api/speed로 값을 수동 주입한다. 이후 실제 센서를
붙이면 그 값으로 이 엔드포인트를 주기적으로 호출하기만 하면 되고, 감지/판정 로직은 그대로
쓸 수 있다. speed_min_driving_kmh(config.yaml) 미만이면 "정차 중"으로 보고 판정을 멈춘다.

캘리브레이션: 서버가 새로 시작될 때는 항상 캘리브레이션부터 돈다. 실행 중(정차 중일 때만)에는
/api/calibration/restart로 다시 돌릴 수 있다(예: 운전자가 바뀌었을 때). 정면이 아닌 방향은
화면이 안 보여 카운트다운을 알 수 없으므로, 각 방향 측정이 끝나면 사용자가 화면을 보고
/api/calibration/ready를 호출(클릭/터치)할 때까지 다음 방향으로 넘어가지 않고 기다린다.

실행:
    python dashboard_server.py
    (프론트는 dashboard/ 에서 npm install && npm run dev로 별도 실행, 기본 API_BASE=
    http://localhost:8000 을 바라봄)
"""

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from src.drowsy.async_inference import LatestFrameInference
from src.drowsy.calibration import (
    DIRECTIONS,
    apply_calibration,
    compute_calibration,
    make_sample,
)
from src.drowsy.face_presence import FacePresenceLatch
from src.drowsy.landmarks import (
    DriverRoiFaceMeshDetector,
    FaceMeshDetector,
    HandMeshDetector,
)
from src.drowsy.metrics import (
    RatioHysteresisGate,
    detect_occlusion,
    head_pose_angles,
)
from src.drowsy.rule_based import RuleBasedDrowsinessDetector
from src.drowsy.utils import load_config

PROJECT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = os.environ.get("ILONA_DROWSY_CONFIG", str(PROJECT_ROOT / "config" / "config.yaml"))
_camera_source_raw = os.environ.get("ILONA_CAMERA_SOURCE", "0")
CAMERA_SOURCE = int(_camera_source_raw) if _camera_source_raw.isdigit() else _camera_source_raw
AUTO_CALIBRATION_READY = os.environ.get("ILONA_CALIBRATION_AUTO_READY", "0") == "1"
HAND_INFERENCE_ENABLED = os.environ.get("ILONA_HAND_INFERENCE", "0") == "1"
# Calibration video is always available. Monitoring video is opt-in so normal
# operation does not spend CPU on landmark drawing and JPEG encoding.
MONITORING_VIDEO_ENABLED = os.environ.get("ILONA_MONITORING_VIDEO", "0") == "1"

# 진단 오버레이(EAR/MAR/PERCLOS, 레벨별 색)를 모니터링 중에만 그릴지.
# 0 으로 두면 이전처럼 모든 프레임에 그린다 - 디버깅용 되돌림 수단.
OVERLAY_ONLY_WHILE_MONITORING = os.environ.get(
    "ILONA_OVERLAY_ONLY_WHILE_MONITORING", "1"
).strip().lower() not in ("", "0", "false", "no")


def _environment_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _environment_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


CAMERA_OPEN_RETRY_SEC = max(
    0.5, _environment_float("ILONA_CAMERA_OPEN_RETRY_SEC", 1.0)
)
HAND_INFERENCE_INTERVAL_SEC = max(
    0.1, _environment_float("ILONA_HAND_INFERENCE_INTERVAL_SEC", 0.5)
)
HAND_RESULT_STALE_SEC = max(
    HAND_INFERENCE_INTERVAL_SEC,
    _environment_float("ILONA_HAND_RESULT_STALE_SEC", 1.0),
)
CALIBRATION_CIRCULAR_MIN_YAW_RANGE_DEG = max(
    0.0,
    _environment_float("ILONA_CALIBRATION_MIN_YAW_RANGE_DEG", 12.0),
)
CALIBRATION_CIRCULAR_MIN_PITCH_RANGE_DEG = max(
    0.0,
    _environment_float("ILONA_CALIBRATION_MIN_PITCH_RANGE_DEG", 8.0),
)
CALIBRATION_CIRCULAR_MAX_RETRIES = max(
    0,
    _environment_int("ILONA_CALIBRATION_CIRCULAR_MAX_RETRIES", 2),
)
JPEG_QUALITY = 70
HISTORY_MAX_SECONDS = 30 * 60  # 히스토리 화면에서 볼 최근 구간 (30분)
DEFAULT_SPEED_KMH = 60.0        # 센서가 없을 때의 기본값 - "일단 주행 중"으로 가정해 기존 데모 동작 유지
POST_CALIBRATION_STABLE_SEC = max(
    1.0, _environment_float("ILONA_POST_CALIBRATION_STABLE_SEC", 2.0)
)
FACE_DETECTION_CONFIDENCE = min(
    1.0, max(0.05, _environment_float("ILONA_FACE_DETECTION_CONFIDENCE", 0.25))
)
FACE_TRACKING_CONFIDENCE = min(
    1.0, max(0.05, _environment_float("ILONA_FACE_TRACKING_CONFIDENCE", 0.25))
)
FACE_ABSENCE_GRACE_SEC = max(
    0.0, _environment_float("ILONA_FACE_ABSENCE_GRACE_SEC", 3.0)
)
DRIVER_ROI_ENABLED = os.environ.get("ILONA_DRIVER_ROI_ENABLED", "1") == "1"
DRIVER_ROI_FULL_FRAME_FALLBACK = (
    os.environ.get("ILONA_DRIVER_ROI_FULL_FRAME_FALLBACK", "1") == "1"
)
DRIVER_ROI_FALLBACK_INTERVAL_FRAMES = max(
    1, _environment_int("ILONA_DRIVER_ROI_FALLBACK_INTERVAL_FRAMES", 1)
)
DRIVER_ROI = (
    # The ROI is an optional inference hint, never a face-validity boundary.
    # Use the full camera frame by default: live logs showed that x_min=0.32
    # cut through the driver's face and caused long false no-face streaks.
    _environment_float("ILONA_DRIVER_ROI_X_MIN", 0.0),
    _environment_float("ILONA_DRIVER_ROI_Y_MIN", 0.0),
    _environment_float("ILONA_DRIVER_ROI_X_MAX", 1.0),
    _environment_float("ILONA_DRIVER_ROI_Y_MAX", 1.0),
)
logger = logging.getLogger(__name__)


class RollingPerformance:
    """최근 프레임의 단계별 지연을 보관하고 p50/p95/p99를 계산한다."""

    def __init__(self, maxlen: int = 900):
        self.lock = threading.Lock()
        self.samples: dict[str, deque[float]] = {}
        self.maxlen = maxlen

    def record(self, **values_ms: float | None) -> None:
        with self.lock:
            for name, value in values_ms.items():
                if value is None:
                    continue
                self.samples.setdefault(name, deque(maxlen=self.maxlen)).append(float(value))

    def snapshot(self) -> dict:
        with self.lock:
            copied = {name: list(values) for name, values in self.samples.items()}
        result = {}
        for name, values in copied.items():
            if not values:
                continue
            array = np.asarray(values, dtype=np.float64)
            result[name] = {
                "count": int(array.size),
                "mean_ms": round(float(array.mean()), 3),
                "p50_ms": round(float(np.percentile(array, 50)), 3),
                "p95_ms": round(float(np.percentile(array, 95)), 3),
                "p99_ms": round(float(np.percentile(array, 99)), 3),
                "max_ms": round(float(array.max()), 3),
            }
        loop_mean = result.get("loop_total", {}).get("mean_ms")
        return {
            "window_max_samples": self.maxlen,
            "observed_fps": round(1000.0 / loop_mean, 3) if loop_mean else None,
            "stages": result,
        }


class SharedState:
    """감지 스레드가 쓰고 API 핸들러가 읽는 공유 상태. 스레드 간 공유라 락으로 보호한다."""

    def __init__(self):
        self.lock = threading.Lock()
        self.frame_jpeg: bytes | None = None
        self.mode = "waiting"  # "waiting" | "calibration" | "stabilizing" | "monitoring"
        self.calibration_info: dict | None = None
        self.status: dict | None = None
        # (timestamp, "normal"|"level1"|"level2"|"level3") 구간 시작 이벤트 로그.
        # 상태가 바뀔 때만 추가하므로(연속 구간은 1건), /api/history에서 다음 이벤트까지의
        # 간격을 구간 길이로 계산한다.
        self.history: deque[tuple[float, str]] = deque()
        self.session_started_at = time.time()
        self.session_id: str | None = None
        self.session_start_event = threading.Event()
        # 차량 속도(km/h). 센서 연동 전까지는 /api/speed로 수동 주입.
        self.speed_kmh = DEFAULT_SPEED_KMH
        self.speed_min_driving_kmh = 5.0  # detection_loop 시작 시 config 값으로 덮어씀
        # 사용자가 /api/calibration/restart를 호출하면 이 이벤트가 set되고,
        # 모니터링 루프가 다음 프레임에서 이를 보고 캘리브레이션 단계로 돌아간다.
        self.restart_calibration_event = threading.Event()
        # Orin이 4초 윈도우 3연속 CLEAR로 회복을 확정하면 set된다. 모니터링 루프가
        # 다음 프레임에서 detector.reset_escalation()을 호출해 drowsy_ratio EMA와
        # escalation_level을 0으로 되돌린다 - 회복 후 재감지가 최초 감지와 같은
        # 경로(누적 → 레벨 1 → trigger span)를 타게 하기 위함.
        self.reset_escalation_event = threading.Event()
        # 정면이 아닌 방향(위/아래/좌/우)을 보는 동안은 화면이 안 보여서 카운트다운이
        # 끝난 걸 알 수 없다. 그래서 각 방향 측정이 끝나면 다음 방향으로 넘어가기 전에
        # 이 이벤트가 set될 때까지 대기한다 - 사용자가 화면을 다시 보고 클릭/터치해야
        # 다음 방향 측정이 시작된다.
        self.calibration_ready_event = threading.Event()
        self.detector_running = False
        self.detector_error: str | None = None
        self.hand_tracking: dict = {
            "enabled": HAND_INFERENCE_ENABLED,
            "mode": "async_latest_frame" if HAND_INFERENCE_ENABLED else "disabled",
            "interval_ms": round(HAND_INFERENCE_INTERVAL_SEC * 1000, 3),
            "stale_after_ms": round(HAND_RESULT_STALE_SEC * 1000, 3),
        }
        self.monitoring_video_enabled = MONITORING_VIDEO_ENABLED
        self.performance = RollingPerformance(maxlen=900)

    def begin_session(self) -> str:
        """Start a fresh calibration session only after an explicit app action."""
        session_id = uuid.uuid4().hex
        with self.lock:
            self.session_id = session_id
            self.session_started_at = time.time()
            self.mode = "calibration_pending"
            self.status = None
            self.calibration_info = {
                "step": 0,
                "direction": "center",
                "prompt": "카메라를 확인한 뒤 캘리브레이션을 시작합니다",
                "remaining_sec": None,
                "total_steps": len(DIRECTIONS),
                "done": False,
                "waiting_for_ready": True,
                "face_found": None,
                "face_centered": False,
                "sample_count": 0,
                "retry_count": 0,
            }
            self.history.clear()
        # If monitoring is active, make that loop return. The outer detector
        # loop consumes session_start_event and starts calibration from scratch.
        self.restart_calibration_event.set()
        self.session_start_event.set()
        return session_id

    def push_history(self, escalation_level: int, now: float) -> None:
        level_to_state = {0: "normal", 1: "level1", 2: "level2", 3: "level3"}
        state = level_to_state[escalation_level]
        with self.lock:
            if self.history and self.history[-1][1] == state:
                return
            self.history.append((now, state))
            cutoff = now - HISTORY_MAX_SECONDS
            while len(self.history) > 1 and self.history[1][0] < cutoff:
                self.history.popleft()

    def is_driving(self) -> bool:
        with self.lock:
            return self.speed_kmh >= self.speed_min_driving_kmh

    def performance_snapshot(self) -> dict:
        return self.performance.snapshot()


shared = SharedState()
_session_start_callbacks: list[Callable[[str], None]] = []
app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def register_session_start_callback(callback) -> None:
    _session_start_callbacks.append(callback)


def _notify_session_started(session_id: str) -> None:
    for callback in tuple(_session_start_callbacks):
        try:
            callback(session_id)
        except Exception:
            logger.exception("세션 시작 콜백 실패")


def _encode_jpeg(frame) -> bytes:
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    return buf.tobytes() if ok else b""


def _draw_feedback_panel(frame, lines: list[str], color: tuple[int, int, int],
                         progress: float | None = None) -> None:
    """기존 MJPEG 프레임에만 상태를 표시한다. 추가 추론이나 프레임 복사는 하지 않는다."""
    height = 32 + 24 * max(len(lines) - 1, 0)
    width = min(frame.shape[1], 620)
    cv2.rectangle(frame, (0, 0), (width, height), (12, 12, 12), -1)
    for idx, line in enumerate(lines):
        cv2.putText(
            frame, line, (12, 23 + idx * 24),
            cv2.FONT_HERSHEY_SIMPLEX, 0.58, color, 1, cv2.LINE_AA,
        )
    if progress is not None:
        progress = max(0.0, min(progress, 1.0))
        cv2.rectangle(frame, (0, height - 4), (width, height), (50, 50, 50), -1)
        cv2.rectangle(frame, (0, height - 4), (int(width * progress), height), color, -1)


def _draw_calibration_feedback(frame, step_idx: int, total_steps: int, direction: str,
                               remaining_sec: float, duration_sec: float, face_found: bool,
                               face_centered: bool, sample_count: int,
                               retry_count: int) -> None:
    instruction = {
        "center": "LOOK STRAIGHT",
        "circular": "MOVE HEAD IN A WIDE CIRCLE",
    }.get(direction, direction.upper())
    face_text = (
        "FACE OK"
        if face_found and face_centered
        else "CENTER YOUR FACE"
        if face_found
        else "FACE NOT FOUND"
    )
    retry_text = f" | RETRY {retry_count}" if retry_count else ""
    paused_text = "" if face_found and face_centered else " | PAUSED"
    progress = 1.0 - (remaining_sec / max(duration_sec, 0.001))
    _draw_feedback_panel(
        frame,
        [
            f"CALIBRATION {step_idx + 1}/{total_steps}: {instruction}",
            (
                f"TIME {remaining_sec:0.1f}s | {face_text} | "
                f"SAMPLES {sample_count}{retry_text}{paused_text}"
            ),
        ],
        (0, 220, 255) if face_found and face_centered else (0, 80, 255),
        progress,
    )


def _draw_monitoring_feedback(frame, status: dict) -> None:
    level = int(status.get("escalation_level", 0))
    face_text = "FACE OK" if status.get("face_found") else "FACE NOT FOUND"
    _draw_feedback_panel(
        frame,
        [
            f"MONITORING | LEVEL {level} | {face_text}",
            (
                f"EAR {status.get('ear', 0.0):0.3f} | "
                f"MAR {status.get('mar', 0.0):0.3f} | "
                f"PERCLOS {status.get('perclos', 0.0):0.3f}"
            ),
        ],
        (0, 255, 0) if level == 0 else (0, 165, 255),
    )


def _stopped_status_dict(face_found: bool, now: float) -> dict:
    """정차 중(주행 속도 미달)일 때 내보내는 중립 상태 - 트래커는 건드리지 않고(다시
    주행하면 이어서 판단) 화면에는 "정차 중"임이 분명하게 드러나는 값만 채운다."""
    return {
        "ear": 0.0, "mar": 0.0, "perclos": 0.0, "eye_closed_duration": 0.0,
        "eye_closed_long": False, "slow_blink_rate": 0, "yawning": False,
        "head_pitch_deg": 0.0, "head_yaw_deg": 0.0, "head_roll_deg": 0.0,
        "head_reliable": False,
        "nod_rate": 0, "eyes_occluded": False, "mouth_occluded": False,
        "occluded_head_drop": False,
        "nod_active": False, "head_pitch_down_deg": 0.0,
        "ear_threshold_now": 0.0,
        "looking_away": False, "looking_away_duration": 0.0,
        "head_away_min_duration_sec": 0.0,
        "occluded_drop_duration": 0.0,
        "occluded_head_drop_immediate_sec": 0.0,
        "face_found": face_found, "no_face_duration": 0.0,
        "drowsy": False, "drowsy_ratio": 0.0, "escalation_level": 0,
        "reasons": ["vehicle_stopped"], "timestamp": now,
    }


def detection_loop() -> None:
    # Probe the camera before allocating MediaPipe/TFLite models. When a USB
    # camera is absent, this function is retried periodically; constructing
    # native model graphs on every failed probe can exhaust the process even
    # though close() is called immediately afterwards.
    if isinstance(CAMERA_SOURCE, int):
        device_path = Path(f"/dev/video{CAMERA_SOURCE}")
        if not device_path.exists():
            raise RuntimeError(f"카메라 장치 {device_path}가 없습니다.")
    if isinstance(CAMERA_SOURCE, str) and CAMERA_SOURCE.startswith("gst:"):
        cap = cv2.VideoCapture(CAMERA_SOURCE.removeprefix("gst:"), cv2.CAP_GSTREAMER)
    else:
        cap = cv2.VideoCapture(CAMERA_SOURCE)
    if not cap.isOpened():
        cap.release()
        raise RuntimeError(f"카메라 {CAMERA_SOURCE}를 열 수 없습니다.")
    face_mesh = None
    hand_worker = None
    try:
        face_mesh = (
            DriverRoiFaceMeshDetector(
                min_detection_confidence=FACE_DETECTION_CONFIDENCE,
                min_tracking_confidence=FACE_TRACKING_CONFIDENCE,
                roi=DRIVER_ROI,
                full_frame_fallback=DRIVER_ROI_FULL_FRAME_FALLBACK,
                fallback_interval_frames=DRIVER_ROI_FALLBACK_INTERVAL_FRAMES,
            )
            if DRIVER_ROI_ENABLED
            else FaceMeshDetector(
                min_detection_confidence=FACE_DETECTION_CONFIDENCE,
                min_tracking_confidence=FACE_TRACKING_CONFIDENCE,
            )
        )
        hand_worker = LatestFrameInference(
            enabled=HAND_INFERENCE_ENABLED,
            detector_factory=HandMeshDetector,
            result_mapper=lambda result: result.points,
            interval_sec=HAND_INFERENCE_INTERVAL_SEC,
            stale_after_sec=HAND_RESULT_STALE_SEC,
            on_inference=lambda elapsed_ms: shared.performance.record(
                hand_inference=elapsed_ms
            ),
            name="hand-landmarker",
        )
        hand_worker.start()
        while True:
            # Camera/model processes may be ready before the phone app. Do not
            # calibrate or monitor until the driver explicitly starts a session.
            shared.session_start_event.wait()
            shared.session_start_event.clear()
            # 매 (재)캘리브레이션마다 config.yaml을 다시 읽는다 - 서버를 안 내려도
            # 임계값을 바꾸고 재캘리브레이션 버튼만 눌러서 새 값을 반영할 수 있게.
            cfg = load_config(CONFIG_PATH)
            base_rule_cfg = cfg["rule_based"]
            with shared.lock:
                shared.speed_min_driving_kmh = base_rule_cfg.get("speed_min_driving_kmh", 5.0)
                shared.restart_calibration_event.clear()

            rule_cfg = _run_calibration(cap, face_mesh, base_rule_cfg)
            _wait_for_post_calibration_stability(cap, face_mesh, rule_cfg)
            detector = RuleBasedDrowsinessDetector(rule_cfg)
            _run_monitoring(cap, face_mesh, hand_worker, rule_cfg, detector)
            # _run_monitoring은 재캘리브레이션 요청이 들어오면만 리턴한다 - 루프 top으로
            # 돌아가 캘리브레이션부터 다시 시작.
    finally:
        cap.release()
        if face_mesh is not None:
            face_mesh.close()
        if hand_worker is not None:
            hand_worker.stop()


def _face_geometry(
    points: np.ndarray,
    frame_shape: tuple[int, ...],
) -> tuple[bool, dict[str, float]]:
    """Return diagnostics only; every detected face in the full frame is valid."""
    frame_h, frame_w = frame_shape[:2]
    center_x = float(points[:, 0].mean()) / frame_w
    center_y = float(points[:, 1].mean()) / frame_h
    width_ratio = float(points[:, 0].max() - points[:, 0].min()) / frame_w
    return True, {
        "center_x": center_x,
        "center_y": center_y,
        "width_ratio": width_ratio,
        "full_frame_accepted": True,
    }


def _wait_for_calibration_ready(
    cap,
    face_mesh,
    step_idx: int,
    direction: str,
    prompt: str,
) -> None:
    """다음 방향 측정을 시작하기 전, 사용자가 화면을 보고 준비 완료를 알릴 때까지 대기한다.

    카메라는 계속 읽어 영상 스트림이 끊기지 않게 하되(사용자가 화면으로 돌아왔는지
    스스로 확인할 수 있어야 하므로), 측정 자체는 하지 않는다.
    """
    shared.calibration_ready_event.clear()
    with shared.lock:
        shared.calibration_info = {
            "step": step_idx, "direction": direction, "prompt": prompt,
            "remaining_sec": None, "total_steps": len(DIRECTIONS),
            "done": False, "waiting_for_ready": True,
            "face_found": None, "sample_count": 0, "retry_count": 0,
        }
    if AUTO_CALIBRATION_READY:
        return
    face_presence = FacePresenceLatch(FACE_ABSENCE_GRACE_SEC)
    while not shared.calibration_ready_event.is_set():
        ok, frame = cap.read()
        if ok:
            frame = cv2.flip(frame, 1)
            tick = time.monotonic()
            result = face_mesh.process(frame)
            face_present = face_presence.update(result.found, tick)
            _draw_feedback_panel(
                frame,
                [
                    "CALIBRATION READY",
                    (
                        "FACE OK | TAP START"
                        if face_present
                        else "FACE NOT FOUND | MOVE INTO CAMERA VIEW"
                    ),
                ],
                (0, 220, 255) if face_present else (0, 80, 255),
            )
            with shared.lock:
                shared.calibration_info = {
                    "step": step_idx,
                    "direction": direction,
                    "prompt": prompt,
                    "remaining_sec": None,
                    "total_steps": len(DIRECTIONS),
                    "done": False,
                    "waiting_for_ready": True,
                    "face_found": face_present,
                    "raw_face_found": result.found,
                    "detection_source": result.source,
                    "face_centered": face_present,
                    "sample_count": 0,
                    "retry_count": 0,
                }
                shared.frame_jpeg = _encode_jpeg(frame)
        else:
            time.sleep(0.03)


def _run_calibration(cap, face_mesh, rule_cfg: dict) -> dict:
    """정면 5초 + 고개 회전 5초 절차를, 매 프레임 진행 상황과 함께
    shared state에 반영하면서(웹 프론트가 볼 수 있게) 직접 돌린다."""
    duration_sec = rule_cfg["calibration_seconds"]
    samples_by_direction: dict[str, list] = {}

    with shared.lock:
        shared.mode = "calibration"

    directions_local = list(DIRECTIONS)
    retry_counts: dict[str, int] = {}
    step_idx = 0
    while step_idx < len(directions_local):
        direction, prompt = directions_local[step_idx]
        _wait_for_calibration_ready(
            cap,
            face_mesh,
            step_idx,
            direction,
            prompt,
        )

        samples = []
        face_presence = FacePresenceLatch(FACE_ABSENCE_GRACE_SEC)
        valid_elapsed_sec = 0.0
        last_tick = time.monotonic()
        while valid_elapsed_sec < duration_sec:
            tick = time.monotonic()
            frame_delta_sec = min(max(tick - last_tick, 0.0), 0.25)
            last_tick = tick
            ok, frame = cap.read()
            if not ok:
                continue
            frame = cv2.flip(frame, 1)
            result = face_mesh.process(frame)

            face_present = face_presence.update(result.found, tick)
            face_centered = face_present
            if result.found:
                face_centered, _geometry = _face_geometry(
                    result.points, frame.shape
                )

            if face_present:
                valid_elapsed_sec += frame_delta_sec
            if result.found:
                samples.append(
                    make_sample(frame, result.points, result.transform)
                )

            yaw_range_deg = (
                max(sample.yaw for sample in samples)
                - min(sample.yaw for sample in samples)
                if samples
                else 0.0
            )
            pitch_range_deg = (
                max(sample.pitch for sample in samples)
                - min(sample.pitch for sample in samples)
                if samples
                else 0.0
            )
            remaining = max(duration_sec - valid_elapsed_sec, 0.0)
            _draw_calibration_feedback(
                frame=frame,
                step_idx=step_idx,
                total_steps=len(directions_local),
                direction=direction,
                remaining_sec=remaining,
                duration_sec=duration_sec,
                face_found=face_present,
                face_centered=face_centered,
                sample_count=len(samples),
                retry_count=retry_counts.get(direction, 0),
            )
            with shared.lock:
                shared.mode = "calibration"
                shared.calibration_info = {
                    "step": step_idx, "direction": direction, "prompt": prompt,
                    "remaining_sec": remaining, "total_steps": len(directions_local), "done": False,
                    "waiting_for_ready": False,
                    "face_found": face_present,
                    "raw_face_found": result.found,
                    "detection_source": result.source,
                    "face_centered": face_centered,
                    "sample_count": len(samples),
                    "retry_count": retry_counts.get(direction, 0),
                    "yaw_range_deg": round(yaw_range_deg, 2),
                    "pitch_range_deg": round(pitch_range_deg, 2),
                }
                shared.frame_jpeg = _encode_jpeg(frame)
                
        # 회전 검증 로직
        if direction == "circular":
            yaws = [sample.yaw for sample in samples]
            pitches = [sample.pitch for sample in samples]
            yaw_range_deg = max(yaws) - min(yaws) if yaws else 0.0
            pitch_range_deg = max(pitches) - min(pitches) if pitches else 0.0
            # A useful pose baseline does not require both axes to clear a
            # hard threshold. Drivers commonly rotate mostly horizontally or
            # vertically, and the old AND requirement could loop forever even
            # while Face Landmarker was detecting a centered face.
            range_sufficient = bool(
                yaws
                and (
                    yaw_range_deg
                    >= CALIBRATION_CIRCULAR_MIN_YAW_RANGE_DEG
                    or pitch_range_deg
                    >= CALIBRATION_CIRCULAR_MIN_PITCH_RANGE_DEG
                )
            )
            if not range_sufficient:
                retry_count = retry_counts.get(direction, 0) + 1
                retry_counts[direction] = retry_count
                if retry_count <= CALIBRATION_CIRCULAR_MAX_RETRIES:
                    directions_local[step_idx] = (
                        direction,
                        "회전 범위가 작습니다. 고개를 더 크게 돌려주세요!",
                    )
                    continue
                logger.warning(
                    "회전 범위 제한 상태로 캘리브레이션을 계속합니다: "
                    "yaw_range=%.2f pitch_range=%.2f retries=%d",
                    yaw_range_deg,
                    pitch_range_deg,
                    retry_count,
                )

        directions_local[step_idx] = DIRECTIONS[step_idx]  # 다음번 재시작 시 원래 문구 복구
        samples_by_direction[direction] = samples
        step_idx += 1

    calib = compute_calibration(samples_by_direction)
    if calib is not None:
        rule_cfg = apply_calibration(rule_cfg, calib)

    return rule_cfg


def _wait_for_post_calibration_stability(
    cap,
    face_mesh,
    rule_cfg: dict,
) -> None:
    """Require a stable front-facing pose before the detector gets fresh state."""
    stable_elapsed = 0.0
    last_tick = time.monotonic()
    yaw_baseline = float(rule_cfg.get("head_yaw_neutral_deg", 0.0))
    pitch_baseline = float(rule_cfg.get("ear_pose_pitch_baseline", 0.0))
    face_presence = FacePresenceLatch(FACE_ABSENCE_GRACE_SEC)
    last_pose_stable = False
    while stable_elapsed < POST_CALIBRATION_STABLE_SEC:
        tick = time.monotonic()
        delta = min(max(tick - last_tick, 0.0), 0.25)
        last_tick = tick
        ok, frame = cap.read()
        if not ok:
            continue
        frame = cv2.flip(frame, 1)
        result = face_mesh.process(frame)
        face_present = face_presence.update(result.found, tick)
        centered = face_present
        pose_stable = last_pose_stable if face_present else False
        if result.found:
            pose_stable = False
            centered, _geometry = _face_geometry(result.points, frame.shape)
            if result.transform is not None:
                pitch, yaw, roll = head_pose_angles(result.transform)
                pose_stable = (
                    abs(pitch - pitch_baseline) <= 12.0
                    and abs(yaw - yaw_baseline) <= 18.0
                    and abs(roll) <= 15.0
                )
                last_pose_stable = pose_stable
        valid = bool(face_present and pose_stable)
        stable_elapsed = stable_elapsed + delta if valid else 0.0
        remaining = max(POST_CALIBRATION_STABLE_SEC - stable_elapsed, 0.0)
        _draw_feedback_panel(
            frame,
            [
                "정면으로 돌아와 주세요",
                f"안정화 {POST_CALIBRATION_STABLE_SEC - remaining:.1f}/"
                f"{POST_CALIBRATION_STABLE_SEC:.1f}s",
            ],
            (70, 210, 255) if valid else (70, 70, 255),
            (
                stable_elapsed / POST_CALIBRATION_STABLE_SEC
                if POST_CALIBRATION_STABLE_SEC > 0
                else 1.0
            ),
        )
        with shared.lock:
            shared.mode = "stabilizing"
            shared.status = None
            shared.calibration_info = {
                "step": len(DIRECTIONS),
                "direction": "center_return",
                "prompt": "정면으로 돌아와 잠시 유지해주세요",
                "remaining_sec": remaining,
                "total_steps": len(DIRECTIONS) + 1,
                "done": False,
                "waiting_for_ready": False,
                "face_found": face_present,
                "raw_face_found": result.found,
                "detection_source": result.source,
                "face_centered": centered,
                "pose_stable": pose_stable,
                "sample_count": 0,
                "retry_count": 0,
            }
            shared.frame_jpeg = _encode_jpeg(frame)

    with shared.lock:
        shared.calibration_info = {
            "step": len(DIRECTIONS) + 1,
            "direction": None,
            "prompt": None,
            "remaining_sec": 0.0,
            "total_steps": len(DIRECTIONS) + 1,
            "done": True,
            "waiting_for_ready": False,
            "face_found": True,
            "face_centered": True,
            "pose_stable": True,
            "sample_count": 0,
            "retry_count": 0,
        }


def _run_monitoring(
    cap,
    face_mesh,
    hand_worker: LatestFrameInference,
    rule_cfg: dict,
    detector: RuleBasedDrowsinessDetector,
) -> None:
    """재캘리브레이션이 요청될 때까지 계속 돈다 (요청되면 리턴해서 바깥 루프가
    캘리브레이션부터 다시 시작하게 한다)."""
    # Hand는 보조 입력이며 별도 최신-frame 작업자에서만 실행한다.
    monitoring_started = time.monotonic()
    stable_face_seen = False
    last_valid_status: dict | None = None
    face_presence = FacePresenceLatch(FACE_ABSENCE_GRACE_SEC)
    last_render_points: np.ndarray | None = None
    occlusion_window = float(
        rule_cfg.get("occlusion_smoothing_window_sec", 1.0)
    )
    occlusion_enter = float(
        rule_cfg.get("occlusion_smoothing_enter_ratio", 0.5)
    )
    occlusion_exit = float(
        rule_cfg.get("occlusion_smoothing_exit_ratio", 0.2)
    )
    eye_occlusion_gate = RatioHysteresisGate(
        occlusion_window, occlusion_enter, occlusion_exit
    )
    mouth_occlusion_gate = RatioHysteresisGate(
        occlusion_window, occlusion_enter, occlusion_exit
    )
    while not shared.restart_calibration_event.is_set():
        loop_start_ns = time.perf_counter_ns()
        read_start_ns = loop_start_ns
        ok, frame = cap.read()
        read_end_ns = time.perf_counter_ns()
        if not ok:
            continue
        frame = cv2.flip(frame, 1)
        # 실행 간격이 지난 경우에만 복사본을 제출한다. 결과를 기다리지는 않는다.
        hand_worker.submit(frame)
        face_start_ns = time.perf_counter_ns()
        result = face_mesh.process(frame)
        face_end_ns = time.perf_counter_ns()
        face_present = face_presence.update(result.found, time.monotonic())
        if result.found and result.points is not None:
            last_render_points = result.points.copy()
        elif not face_present:
            last_render_points = None
        
        # 오래되지 않은 가장 최근 Hand 결과만 사용한다.
        latest_hand_points = hand_worker.latest()
        
        now = time.time()
        driving = shared.is_driving()

        # 회복 확정 뒤 첫 프레임에서 에스컬레이션 이력을 지운다. 눈/입/머리자세
        # 트래커는 유지되므로 이 프레임의 졸음 판정 자체는 영향받지 않는다.
        if shared.reset_escalation_event.is_set():
            shared.reset_escalation_event.clear()
            detector.reset_escalation(now)

        occlusion_start_ns = time.perf_counter_ns()
        eyes_occluded = mouth_occluded = False
        occlusion_diag = None
        pitch = yaw = roll = 0.0
        if driving and result.found:
            if result.transform is not None:
                pitch, yaw, roll = head_pose_angles(result.transform)
            raw_eyes_occluded, raw_mouth_occluded, occlusion_diag = detect_occlusion(
                frame,
                result.points,
                rule_cfg,
                latest_hand_points,
                pitch=pitch,
            )
            eyes_occluded, eye_occluded_ratio = eye_occlusion_gate.update(
                raw_eyes_occluded, now
            )
            mouth_occluded, mouth_occluded_ratio = mouth_occlusion_gate.update(
                raw_mouth_occluded, now
            )
            occlusion_diag.update(
                {
                    "eyes_occluded_raw": bool(raw_eyes_occluded),
                    "mouth_occluded_raw": bool(raw_mouth_occluded),
                    "eye_occluded_ratio": round(eye_occluded_ratio, 3),
                    "mouth_occluded_ratio": round(mouth_occluded_ratio, 3),
                    "occlusion_enter_ratio": occlusion_enter,
                    "occlusion_exit_ratio": occlusion_exit,
                    "eyes_occluded_smoothed": bool(eyes_occluded),
                    "mouth_occluded_smoothed": bool(mouth_occluded),
                }
            )
        occlusion_end_ns = time.perf_counter_ns()

        rule_start_ns = time.perf_counter_ns()
        face_centered = False
        geometry: dict[str, float] | None = None
        if result.found:
            face_centered, geometry = _face_geometry(result.points, frame.shape)
        roi_valid = bool(
            occlusion_diag
            and float(occlusion_diag.get("skin_ref_mean", 0.0)) > 0.0
            and float(occlusion_diag.get("eye_mean", 0.0)) > 0.0
            and float(occlusion_diag.get("eye_sharp_raw", 0.0)) > 0.0
        )
        pose_valid_pre = bool(
            result.found
            and result.transform is not None
            and float(rule_cfg.get("head_pitch_up_unreliable_deg", -90.0))
            < pitch
            < float(rule_cfg["head_pitch_unreliable_deg"])
            and abs(yaw - float(rule_cfg["head_yaw_neutral_deg"]))
            < float(rule_cfg["head_yaw_unreliable_deg"])
            and abs(roll) <= 20.0
        )
        detector_input_valid = bool(
            driving and result.found and roi_valid
        )
        if driving:
            if detector_input_valid:
                status = detector.update(result.points, transform=result.transform,
                                          eyes_occluded=eyes_occluded, mouth_occluded=mouth_occluded, now=now)
                status_dict = asdict(status)
                last_valid_status = deepcopy(status_dict)
                shared.push_history(status.escalation_level, now)
            elif face_present:
                status_dict = (
                    deepcopy(last_valid_status)
                    if last_valid_status is not None
                    else _stopped_status_dict(True, now)
                )
                status_dict.update(
                    {
                        "face_found": True,
                        "head_pitch_deg": pitch,
                        "head_yaw_deg": yaw,
                        "head_roll_deg": roll,
                        "head_reliable": False,
                        "drowsy": False,
                        "reasons": [
                            "quality_gate_paused"
                            if result.found
                            else "face_detection_grace"
                        ],
                    }
                )
            else:
                status = detector.update_face_absent(now=now)
                status_dict = asdict(status)
                shared.push_history(status.escalation_level, now)
            status_dict["timestamp"] = now
        else:
            # 정차 중에는 감지기 트래커를 건드리지 않고(다시 주행하면 이어서 판단),
            # 히스토리에도 기록하지 않는다 - 정차는 "졸음 없음"이 아니라 "판단 보류"다.
            status_dict = _stopped_status_dict(result.found, now)

        # UI와 상태 머신은 단일 프레임 누락이 아니라 grace가 끝난 뒤에만
        # 얼굴 미검출로 전환한다. 누락 중에는 새 EAR/MAR를 만들지 않는다.
        status_dict["face_found"] = face_present
        status_dict["raw_face_found"] = result.found

        status_dict["speed_kmh"] = shared.speed_kmh
        status_dict["is_driving"] = driving
        status_dict["occlusion_diag"] = occlusion_diag
        status_dict["ear_baseline"] = float(
            rule_cfg.get(
                "ear_pose_intercept",
                float(rule_cfg["ear_threshold"])
                / max(float(rule_cfg.get("ear_closed_ratio", 0.75)), 0.01),
            )
        )
        pose_valid = bool(
            pose_valid_pre and status_dict.get("head_reliable", False)
        )
        looking_away_valid = bool(status_dict.get("looking_away", False))
        intervention_valid = bool(
            driving
            and result.found
            and roi_valid
            and (pose_valid or looking_away_valid)
        )
        if intervention_valid:
            stable_face_seen = True
        status_dict["intervention_valid"] = intervention_valid
        status_dict["no_face_critical_valid"] = bool(
            driving
            and stable_face_seen
            and not face_present
            and time.monotonic() - monitoring_started >= 3.0
        )
        status_dict["quality"] = {
            "face_centered": face_present,
            "full_frame_acceptance": True,
            "pose_valid": pose_valid,
            "roi_valid": roi_valid,
            "intervention_valid": intervention_valid,
            "geometry": geometry,
            "detection_source": result.source,
        }
        status_dict["session_id"] = shared.session_id
        decision_monotonic_ns = time.monotonic_ns()
        status_dict["_decision_monotonic_ns"] = decision_monotonic_ns
        rule_end_ns = time.perf_counter_ns()

        render_encode_ms = None
        frame_jpeg = None
        if MONITORING_VIDEO_ENABLED:
            render_start_ns = time.perf_counter_ns()
            # 디버깅 영상을 명시적으로 켠 경우에만 그리기와 JPEG 인코딩을 수행한다.
            if face_present and last_render_points is not None:
                for pt in last_render_points:
                    cv2.circle(frame, (int(pt[0]), int(pt[1])), 1, (0, 255, 0), -1)
            if latest_hand_points is not None:
                for pt in latest_hand_points:
                    cv2.circle(frame, (int(pt[0]), int(pt[1])), 3, (0, 0, 255), -1)
            # EAR/MAR/PERCLOS 오버레이는 모니터링 중에만 그린다.
            # 이전에는 MONITORING_VIDEO_ENABLED 만 보고 모드와 무관하게 매
            # 프레임에 그렸다. /video 는 캘리브레이션 화면과 대시보드가
            # 공유하는 단일 스트림이고(프레임을 한 번만 인코딩해 모든
            # 클라이언트에 보낸다) 그래서 캘리브레이션 화면에도
            # "MONITORING | LEVEL n | EAR ..." 가 떴다. 캘리브레이션
            # 안내는 _draw_calibration_feedback 이 따로 그린다.
            overlay_mode = "monitoring"
            if OVERLAY_ONLY_WHILE_MONITORING:
                with shared.lock:
                    overlay_mode = shared.mode
            if overlay_mode == "monitoring":
                _draw_monitoring_feedback(frame, status_dict)
            frame_jpeg = _encode_jpeg(frame)
            render_encode_ms = (time.perf_counter_ns() - render_start_ns) / 1_000_000.0

        with shared.lock:
            shared.mode = "monitoring"
            shared.status = status_dict
            shared.hand_tracking = hand_worker.status()
            # 캘리브레이션의 마지막 프레임이 남지 않도록 비활성 시 None으로 갱신한다.
            shared.frame_jpeg = frame_jpeg
        loop_end_ns = time.perf_counter_ns()
        shared.performance.record(
            camera_read=(read_end_ns - read_start_ns) / 1_000_000.0,
            face_inference=(face_end_ns - face_start_ns) / 1_000_000.0,
            occlusion=(occlusion_end_ns - occlusion_start_ns) / 1_000_000.0,
            rule_level=(rule_end_ns - rule_start_ns) / 1_000_000.0,
            decision_total=(rule_end_ns - read_end_ns) / 1_000_000.0,
            render_encode=render_encode_ms,
            loop_total=(loop_end_ns - loop_start_ns) / 1_000_000.0,
        )


@app.on_event("startup")
def _start_detection_thread() -> None:
    def run() -> None:
        # USB UVC cameras can briefly reject VideoCapture while they are
        # settling after a restart or reconnect.  Do not leave the phone UI
        # permanently on Connecting after that single transient failure.
        while True:
            with shared.lock:
                shared.detector_running = True
                shared.detector_error = None
            try:
                detection_loop()
                logger.warning("졸음 감지 루프가 예기치 않게 종료되어 재시도합니다.")
            except Exception as exc:
                logger.exception(
                    "졸음 감지 루프 오류: %.1f초 후 카메라 연결을 재시도합니다.",
                    CAMERA_OPEN_RETRY_SEC,
                )
                with shared.lock:
                    shared.detector_error = str(exc)
            finally:
                with shared.lock:
                    shared.detector_running = False
            time.sleep(CAMERA_OPEN_RETRY_SEC)

    threading.Thread(target=run, name="drowsiness-detector", daemon=True).start()


@app.get("/api/health")
def health():
    with shared.lock:
        return {
            "detector_running": shared.detector_running,
            "detector_error": shared.detector_error,
            "mode": shared.mode,
            "session_id": shared.session_id,
            "camera_source": CAMERA_SOURCE,
            "status_ready": shared.status is not None,
            "hand_tracking": shared.hand_tracking,
            "monitoring_video_enabled": shared.monitoring_video_enabled,
            "face_detection_policy": {
                "detection_confidence": FACE_DETECTION_CONFIDENCE,
                "tracking_confidence": FACE_TRACKING_CONFIDENCE,
                "full_frame_acceptance": True,
                "absence_grace_sec": FACE_ABSENCE_GRACE_SEC,
                "driver_roi_enabled": DRIVER_ROI_ENABLED,
                "driver_roi": DRIVER_ROI,
                "full_frame_fallback": DRIVER_ROI_FULL_FRAME_FALLBACK,
                "fallback_interval_frames": DRIVER_ROI_FALLBACK_INTERVAL_FRAMES,
            },
            "calibration": shared.calibration_info,
            "escalation_level": (
                shared.status.get("escalation_level") if shared.status is not None else None
            ),
        }


@app.post("/api/session/start")
def start_session():
    # The Vue calibration view and the stable frontend bridge can be loaded by
    # more than one phone tab. A duplicate mount must not reset an active
    # calibration back to calibration_pending while the detector thread is
    # already waiting on /api/calibration/ready.
    with shared.lock:
        active_session_id = shared.session_id
        active_mode = shared.mode
    if active_session_id and active_mode in {
        "calibration_pending",
        "calibration",
        "stabilizing",
    }:
        return {
            "ok": True,
            "session_id": active_session_id,
            "mode": active_mode,
            "reused": True,
        }
    session_id = shared.begin_session()
    _notify_session_started(session_id)
    return {
        "ok": True,
        "session_id": session_id,
        "mode": "calibration_pending",
        "reused": False,
    }


@app.get("/api/video_feed")
def video_feed():
    def gen():
        while True:
            with shared.lock:
                frame = shared.frame_jpeg
            if frame:
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            time.sleep(0.03)  # ~30fps 상한 (카메라/감지 루프보다 빠르게 돌 필요 없음)
    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/video", include_in_schema=False)
def frontend_video_feed():
    """Compatibility path used by the deployed team CameraView component."""
    return video_feed()


@app.websocket("/ws/state")
async def ws_state(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            with shared.lock:
                payload = {
                    "mode": shared.mode,
                    "calibration": shared.calibration_info,
                    "status": shared.status,
                }
            await websocket.send_text(json.dumps(payload))
            await asyncio.sleep(0.1)  # 10Hz - 사람 눈에 실시간으로 보이면서 과도한 트래픽은 피함
    except WebSocketDisconnect:
        pass


class SpeedInput(BaseModel):
    speed_kmh: float


@app.post("/api/speed")
def set_speed(body: SpeedInput):
    """차량 속도 센서가 아직 없어서 수동으로 값을 넣는 엔드포인트.
    실제 센서가 붙으면 그 센서가 이 엔드포인트를 주기적으로 호출하도록만 바꾸면 된다."""
    with shared.lock:
        shared.speed_kmh = max(body.speed_kmh, 0.0)
        min_driving = shared.speed_min_driving_kmh
    return {"speed_kmh": shared.speed_kmh, "is_driving": shared.speed_kmh >= min_driving}


@app.get("/api/speed")
def get_speed():
    with shared.lock:
        speed = shared.speed_kmh
        min_driving = shared.speed_min_driving_kmh
    return {"speed_kmh": speed, "is_driving": speed >= min_driving, "min_driving_kmh": min_driving}


@app.post("/api/calibration/restart")
def restart_calibration():
    """주행 중에는 재캘리브레이션을 막는다 - 운전 중 갑자기 캘리브레이션 화면으로
    전환되면 그 자체가 위험하기 때문에, 정차 중일 때만 허용한다."""
    if shared.is_driving():
        raise HTTPException(status_code=409, detail="주행 중에는 재캘리브레이션을 할 수 없습니다.")
    session_id = shared.begin_session()
    _notify_session_started(session_id)
    return {"ok": True, "session_id": session_id}


@app.post("/api/calibration/ready")
def calibration_ready():
    """방향 전환 대기 중(waiting_for_ready) 사용자가 화면을 보고 준비됐다고 알릴 때 호출."""
    shared.calibration_ready_event.set()
    return {"ok": True}


@app.get("/api/history")
def get_history():
    """최근 세션의 상태 구간(타임라인)과 요약 통계를 계산해 돌려준다.

    history는 "상태가 바뀐 시점"만 기록돼 있으므로, 각 이벤트는 다음 이벤트 시각(또는
    지금)까지를 자신의 구간 길이로 본다.
    """
    now = time.time()
    with shared.lock:
        events = list(shared.history)
        started_at = shared.session_started_at

    empty_counts = {"normal": 0, "level1": 0, "level2": 0, "level3": 0}
    if not events:
        return {
            "timeline": [],
            "stats": {"total_seconds": 0, "counts_pct": empty_counts,
                      "detection_count": 0, "max_level": 0},
        }

    level_of = {"normal": 0, "level1": 1, "level2": 2, "level3": 3}
    timeline = []
    counts_sec = {"normal": 0.0, "level1": 0.0, "level2": 0.0, "level3": 0.0}
    detection_count = 0
    max_level = 0
    for i, (ts, state) in enumerate(events):
        end_ts = events[i + 1][0] if i + 1 < len(events) else now
        duration = max(end_ts - ts, 0.0)
        timeline.append({"state": state, "start_offset_sec": ts - started_at, "seconds": duration})
        counts_sec[state] += duration
        if state != "normal":
            detection_count += 1
        max_level = max(max_level, level_of[state])

    total = sum(counts_sec.values()) or 1.0
    return {
        "timeline": timeline,
        "stats": {
            "total_seconds": total,
            "counts_pct": {k: round(v / total * 100, 1) for k, v in counts_sec.items()},
            "detection_count": detection_count,
            "max_level": max_level,
        },
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
